# -*- coding: utf-8 -*-
#
# Copyright (c) 2026 update it, Inc. All rights reserved.
# Licensed under the Modified BSD License (see COPYING).

import builtins
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from dataclasses import replace
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import random
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile
import zlib

from compression import zstd

from trac.admin.api import AdminCommandManager, AdminCommandError
from trac.attachment import Attachment, AttachmentModule
from trac.attachment_migration import _plain_candidate, convert, recover
from trac.attachment_storage import (
    StorageTransition, UPLOAD_PREFIX, estimate_compressed_size,
    exchange_files, pending_journals, plain_hash, row_state, stat_identity, storage_dir)
from trac.config import Configuration, ConfigurationError
from trac.core import TracError
from trac.db.api import DatabaseManager
from trac.db.pool import PooledConnection
from trac.env import Environment, EnvironmentAdmin
from trac.perm import PermissionError, PermissionSystem
from trac.resource import ResourceNotFound
from trac.test import EnvironmentStub, MockRequest, makeSuite, mkdtemp
from trac.web.api import RequestDone
from trac.web.chrome import Chrome
from trac.wiki.model import WikiPage


PAYLOAD = b'Some compressible text line.\n' * 5000
SHA = hashlib.sha256(PAYLOAD).hexdigest()


class AttachmentStorageTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(default_data=True, path=mkdtemp())
        for name in ('Source', 'Destination'):
            page = WikiPage(self.env, name)
            page.text = 'page'
            page.save('tester', 'fixture')

    def tearDown(self):
        self.env.reset_db_and_disk()

    def _insert(self, filename='data.txt', content=PAYLOAD):
        a = Attachment(self.env, 'wiki', 'Source')
        a.description, a.author = 'description', 'tester'
        a.insert(filename, io.BytesIO(content), len(content))
        return a

    def _fetch(self, filename='data.txt', parent='Source'):
        return Attachment(self.env, 'wiki', parent, filename)

    def _assert_payload(self, a, content=PAYLOAD):
        self.assertEqual(len(content), a.size)
        with a.open() as f:
            self.assertEqual(content, f.read())

    def _disable(self):
        self.env.config.set('attachment', 'compression_enabled', 'false')

    def _enable(self):
        self.env.config.set('attachment', 'compression_enabled', 'true')

    def _command(self, command, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            AdminCommandManager(self.env).execute_command(
                'attachment', command, *args)
        return out.getvalue()

    def _req(self, path, method='GET', headers=None, xsendfile=False,
             authname=None):
        req = MockRequest(self.env, path_info=path, method=method,
                          authname=authname)
        for k, v in (headers or {}).items():
            req.environ['HTTP_' + k.upper().replace('-', '_')] = v
        req.use_xsendfile = xsendfile
        req.xsendfile_header = 'X-Sendfile'
        return req

    def _download(self, method='GET', headers=None, xsendfile=False,
                  authname=None):
        req = self._req('/raw-attachment/wiki/Source/data.txt', method,
                        headers, xsendfile, authname)
        module = AttachmentModule(self.env)
        self.assertTrue(module.match_request(req))
        with self.assertRaises(RequestDone):
            module.process_request(req)
        return req

    def _commit_error(self, committed):
        first = True

        def fail(connection):
            nonlocal first
            if first:
                first = False
                if committed:
                    connection.cnx.commit()
                raise OSError('lost commit result')
            return connection.cnx.commit()

        return patch.object(PooledConnection, 'commit', fail, create=True)

    def test_independent_sqlite_writer_during_upload_and_zstd_verification(self):
        import sqlite3
        from trac import attachment_storage
        for mode in ('delete', 'wal'):
            with self.subTest(mode=mode):
                path = os.path.join(self.env.path, mode)
                uri = 'sqlite:db/trac.db?journal_mode=' + mode
                env = Environment(path, create=True,
                                  options=[('trac', 'database', uri)])
                try:
                    page = WikiPage(env, 'Writer')
                    page.text = 'fixture'
                    page.save('tester', '')
                    dbpath = os.path.join(path, 'db', 'trac.db')
                    probes = []
                    def write_other(stage):
                        with closing(sqlite3.connect(dbpath, timeout=0)) as cn:
                            cn.execute("INSERT INTO system VALUES (?,?)",
                                       ('probe-' + stage, stage))
                            cn.commit()
                            probes.append(stage)

                    class Source(io.BytesIO):
                        def read(self, *args):
                            if self.tell() == 0:
                                write_other('copy')
                            return super().read(*args)

                    decode = attachment_storage.decode
                    def verify(*args, **kwargs):
                        if 'verify' not in probes:
                            write_other('verify')
                        return decode(*args, **kwargs)

                    with patch.object(attachment_storage, 'decode', verify):
                        a = Attachment(env, 'wiki', 'Writer')
                        a.insert('data.txt', Source(PAYLOAD), len(PAYLOAD))
                    self.assertEqual(['copy', 'verify'], probes)
                    self.assertIsNotNone(a._stored)
                    self._assert_payload(a)
                    with closing(sqlite3.connect(dbpath)) as cn:
                        self.assertEqual((mode,), cn.execute(
                            'PRAGMA journal_mode').fetchone())
                        self.assertEqual(('ok',), cn.execute(
                            'PRAGMA integrity_check').fetchone())
                finally:
                    env.shutdown()

    def test_independent_sqlite_writer_during_replacement_hashes(self):
        import sqlite3
        from trac import attachment_storage
        for mode in ('delete', 'wal'):
            with self.subTest(mode=mode):
                root = os.path.join(self.env.path, mode)
                dbpath = os.path.join(root, 'db', 'trac.db')
                env = Environment(root, create=True, options=[
                    ('trac', 'database', 'sqlite:db/trac.db?journal_mode=' + mode)])
                try:
                    page = WikiPage(env, 'Writer')
                    page.text = 'fixture'
                    page.save('tester', '')
                    env.config.set('attachment', 'compression_enabled', 'false')
                    a = Attachment(env, 'wiki', 'Writer')
                    a.insert('data.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
                    copy_hash = attachment_storage.copy_hash
                    for enabled in (True, False):
                        with self.subTest(compression=enabled):
                            env.config.set('attachment', 'compression_enabled',
                                           'true' if enabled else 'false')
                            probes = []

                            def probe(*args, **kwargs):
                                try:
                                    conn = sqlite3.connect(dbpath, timeout=0)
                                    with closing(conn) as db:
                                        db.execute("UPDATE system SET value=value "
                                                   "WHERE name='database_version'")
                                        db.commit()
                                except sqlite3.OperationalError as e:
                                    probes.append(str(e))
                                else:
                                    probes.append('ok')
                                return copy_hash(*args, **kwargs)

                            old = Attachment(env, 'wiki', 'Writer', 'data.txt')
                            a = Attachment(env, 'wiki', 'Writer')
                            a.filename = 'data.txt'
                            with patch.object(attachment_storage, 'copy_hash', probe):
                                a._replace(old, io.BytesIO(PAYLOAD), len(PAYLOAD))
                            self.assertTrue(probes)
                            self.assertEqual(set(probes), {'ok'})
                            self._assert_payload(a)
                            self.assertEqual(enabled, a._stored is not None)
                finally:
                    env.shutdown()

    def test_hotcopy_during_prepare_does_not_publish_speculative_upload(self):
        from trac import attachment_storage
        path = os.path.join(self.env.path, 'live')
        backup = os.path.join(self.env.path, 'backup')
        env = Environment(path, create=True)
        try:
            a = Attachment(env, 'wiki', 'WikiStart')
            a.insert('old.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
            decode = attachment_storage.decode
            def verify(*args, **kwargs):
                if not os.path.exists(backup):
                    with redirect_stdout(io.StringIO()):
                        AdminCommandManager(env).execute_command('hotcopy', backup)
                return decode(*args, **kwargs)
            with patch.object(attachment_storage, 'decode', verify):
                a = Attachment(env, 'wiki', 'WikiStart')
                a.insert('new.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
            self._assert_payload(a)
        finally:
            env.shutdown()
        clone = Environment(backup)
        try:
            self.assertFalse(list(Path(clone.attachments_dir).rglob(
                attachment_storage.UPLOAD_PREFIX + '*')))
            self._assert_payload(Attachment(clone, 'wiki', 'WikiStart', 'old.txt'))
            self.assertEqual(['old.txt'], [a.filename for a in
                             Attachment.select(clone, 'wiki', 'WikiStart')])
            a = Attachment(clone, 'wiki', 'WikiStart')
            a.insert('new.txt', io.BytesIO(PAYLOAD), len(PAYLOAD),
                     exact_filename=True)
            self._assert_payload(a)
        finally:
            clone.shutdown()

    def test_upload_staging_name_is_not_longer_than_stored_name(self):
        # Otherwise uploads fail on Windows if the path of the environment
        # leaves room for the attachment, but not for its staging file.
        for filename in ('README', 'a.x', 'notes.txt', 'foo.docx'):
            with self.subTest(filename=filename):
                attachment = Attachment(self.env, 'wiki', 'Source')
                folder = Path(attachment.legacy_path)
                names = set()

                class Upload(io.BytesIO):
                    def read(stream, size=-1):
                        names.update(p.name for p in
                                     folder.glob(UPLOAD_PREFIX + '*'))
                        return super().read(size)

                attachment.insert(filename, Upload(PAYLOAD), len(PAYLOAD))
                staging, = names
                stored = Path(attachment.legacy_path).name
                self.assertLessEqual(len(staging), len(stored))
                self._assert_payload(attachment)

    def test_hotcopy_reports_upload_which_cannot_be_identified(self):
        base = Path(self.env.path)
        src, dest = base / 'live', base / 'copy'
        env = Environment(str(src), create=True)
        try:
            attachroot = os.fsencode(env.attachments_dir)
            os.makedirs(attachroot, exist_ok=True)
            name = UPLOAD_PREFIX + '0' * 27
            (src / 'htdocs' / name).write_bytes(b'unknown')
            listdir = os.listdir

            def deny(path='.'):
                if path == attachroot:
                    raise builtins.PermissionError(errno.EACCES, 'denied')
                return listdir(path)
            err = io.StringIO()
            with patch('os.listdir', deny), \
                    redirect_stdout(io.StringIO()), redirect_stderr(err):
                rc = AdminCommandManager(env).execute_command(
                    'hotcopy', str(dest))
            self.assertEqual(1, rc)
            self.assertIn(name, err.getvalue())
            self.assertFalse((dest / 'htdocs' / name).exists())
            self.assertTrue((dest / 'db' / 'trac.db').exists())
        finally:
            env.shutdown()

    def test_hotcopy_excludes_aborted_upload_in_relocated_resource(self):
        base = Path(self.env.path)
        for link_at in ('realm', 'bucket', 'resource'):
            with self.subTest(link_at=link_at):
                src, dest = base / link_at, base / (link_at + '-copy')
                env = Environment(str(src), create=True)
                try:
                    a = Attachment(env, 'wiki', 'WikiStart')
                    folder = Path(a.legacy_path)
                    attachment = Attachment(env, 'wiki', 'WikiStart')
                    target = src / 'relocated-store'
                    target.mkdir()
                    link = {'realm': folder.parent.parent,
                            'bucket': folder.parent,
                            'resource': folder}[link_at]
                    link.parent.mkdir(parents=True)
                    try:
                        link.symlink_to(os.path.relpath(target, link.parent),
                                        target_is_directory=True)
                    except OSError:
                        if os.name != 'nt':
                            raise
                        self.skipTest('directory symlink creation unavailable')
                    # No pre-existing DB row for this resource is necessary.
                    class Interrupted(io.BytesIO):
                        def read(stream, size=-1):
                            if stream.tell():
                                name, = folder.glob(UPLOAD_PREFIX + '*')
                                # Not a global filename-based exclusion.
                                (src / 'htdocs' / name.name).write_bytes(b'keep')
                                # A stopped earlier process may have left
                                # a file in either previous staging format.
                                for old in ('0' * 32 + '-' + folder.name,
                                            folder.name[:20] + '0' * 12):
                                    (folder / (UPLOAD_PREFIX + old)).write_bytes(
                                        b'old scratch')
                                with redirect_stdout(io.StringIO()):
                                    rc = AdminCommandManager(env).execute_command(
                                        'hotcopy', str(dest))
                                self.assertEqual(0, rc)
                                raise OSError('upload aborted')
                            return super().read(128 * 1024)
                    with self.assertRaisesRegex(OSError, 'upload aborted'):
                        attachment.insert('unfinished.txt', Interrupted(PAYLOAD),
                                          len(PAYLOAD))
                    self.assertEqual([], list((dest / 'relocated-store').rglob(
                        UPLOAD_PREFIX + '*')))
                    same_name, = (dest / 'htdocs').glob(UPLOAD_PREFIX + '*')
                    self.assertEqual(b'keep', same_name.read_bytes())
                finally:
                    env.shutdown()

    def test_hotcopy_excludes_rejected_replacement_but_keeps_original(self):
        from trac import attachment_storage
        env = Environment(os.path.join(self.env.path, 'live'), create=True)
        backup = os.path.join(self.env.path, 'backup')
        try:
            old = Attachment(env, 'wiki', 'WikiStart')
            old.insert('data.txt', io.BytesIO(b'original'), 8)
            incoming = Attachment(env, 'wiki', 'WikiStart')
            incoming.filename = 'data.txt'
            decode = attachment_storage.decode

            def while_verified(*args, **kwargs):
                result = decode(*args, **kwargs)
                # Real backup while the candidate is prepared. An intervening
                # edit makes the subsequent version comparison reject it.
                with redirect_stdout(io.StringIO()):
                    AdminCommandManager(env).execute_command('hotcopy', backup)
                with env.db_transaction as db:
                    db("UPDATE attachment SET time=time+1 WHERE filename=%s",
                       ('data.txt',))
                return result

            with patch.object(attachment_storage, 'decode', while_verified):
                with self.assertRaisesRegex(TracError, 'changed while uploading'):
                    incoming._replace(old, io.BytesIO(PAYLOAD), len(PAYLOAD))
            self._assert_payload(Attachment(env, 'wiki', 'WikiStart', 'data.txt'),
                                 b'original')
        finally:
            env.shutdown()

        clone = Environment(backup)
        try:
            old = Attachment(clone, 'wiki', 'WikiStart', 'data.txt')
            self._assert_payload(old, b'original')
            files = [p for p in Path(clone.attachments_dir).rglob('*')
                     if p.is_file()]
            self.assertEqual([Path(old.path)], files)
        finally:
            clone.shutdown()

    def test_replacement_rechecks_plain_inode_after_hashing(self):
        self._disable()
        old = self._insert()
        self._enable()
        original = Path(old.path)
        prepare = StorageTransition.prepare

        def swap_after_hash(*args, **kwargs):
            result = prepare(*args, **kwargs)
            other = original.with_suffix('.stage')
            other.write_bytes(PAYLOAD)
            os.replace(other, original)
            return result

        with patch.object(StorageTransition, 'prepare', swap_after_hash):
            with self.assertRaisesRegex(TracError, 'changed during replacement'):
                self._replace(PAYLOAD * 2)
        self._assert_payload(self._fetch())
        self.assertIsNone(self._fetch()._stored)
        self.assertEqual([], pending_journals(self.env))

    @staticmethod
    def _dump_fixture(path):
        if os.path.basename(path).startswith('postgres-'):
            path += '.gz'
        Path(path).write_bytes(b'dump')
        return path

    def test_hotcopy_external_db_uses_backend_name_for_dump(self):
        # Use an existing SQLite transaction for the lock. Exercise the
        # actual hotcopy path and observe the dump request without either
        # external server or credentials in the default unit suite.
        live = Environment(os.path.join(self.env.path, 'live'), create=True)
        try:
            cmd = AdminCommandManager(live)
            with live.db_transaction, patch.object(
                    live, 'backup', side_effect=self._dump_fixture), \
                    redirect_stdout(io.StringIO()):
                for scheme in ('postgres', 'mysql'):
                    live.config.set('trac', 'database', scheme + ':///fixture')
                    dest = os.path.join(self.env.path, scheme)
                    cmd.execute_command('hotcopy', dest)
                    name = scheme + '-db-backup.sql'
                    if scheme == 'postgres':
                        name += '.gz'
                    dbfile = Path(dest) / 'db' / name
                    self.assertEqual(b'dump', dbfile.read_bytes())
                    if os.name != 'nt':
                        self.assertEqual(0o600, stat.S_IMODE(dbfile.stat().st_mode))
                    self.assertEqual([], list(Path(dest).glob('hotcopy-db-*')))
        finally:
            live.shutdown()

    def test_parent_deleted_during_upload_preparation(self):
        env = self.env
        class Source(io.BytesIO):
            def read(self, *args):
                if not self.tell():
                    WikiPage(env, 'Source').delete()
                return super().read(*args)
        a = Attachment(env, 'wiki', 'Source')
        with self.assertRaises(ResourceNotFound):
            a.insert('data.txt', Source(PAYLOAD), len(PAYLOAD))
        self.assertEqual([], list(Attachment.select(env, 'wiki', 'Source')))
        self.assertFalse(any(p.is_file() for p in Path(env.attachments_dir).rglob('*')))

    def test_same_name_won_by_later_upload_during_prepare(self):
        for exact in (False, True):
            name = 'test-%s.txt' % exact
            later = Attachment(self.env, 'wiki', 'Source')
            class Source(io.BytesIO):
                def read(self, *args):
                    if not self.tell():
                        later.insert(name, io.BytesIO(PAYLOAD), len(PAYLOAD))
                    return super().read(*args)
            first = Attachment(self.env, 'wiki', 'Source')
            with self.subTest(exact=exact):
                if exact:
                    with self.assertRaises(TracError):
                        first.insert(name, Source(PAYLOAD * 2), len(PAYLOAD) * 2,
                                     exact_filename=True)
                else:
                    first.insert(name, Source(PAYLOAD * 2), len(PAYLOAD) * 2)
                    self.assertEqual('test-False.2.txt', first.filename)
                    self._assert_payload(first, PAYLOAD * 2)
                self._assert_payload(self._fetch(name))
                self.assertEqual([], pending_journals(self.env))

    def test_default_compression_explicit_metadata_and_open(self):
        a = self._insert()
        self.assertIsNotNone(a._stored)
        self.assertFalse(os.path.exists(a.legacy_path))
        self.assertLess(os.path.getsize(a.path), a.size)
        self.assertEqual(SHA, a._stored.sha256)
        self.assertEqual(a._stored, self._fetch()._stored)
        self._assert_payload(self._fetch())
        self.assertEqual([], pending_journals(self.env))

    def test_disabled_and_configuration_changes(self):
        a = self._insert()
        original = a._stored
        self._disable()
        plain = self._insert('plain.txt')
        self.assertIsNone(plain._stored)
        self.assertEqual(PAYLOAD, Path(plain.path).read_bytes())
        self.env.config.set('attachment', 'compression_level', '19')
        self.assertEqual(original, self._fetch()._stored)
        self._assert_payload(self._fetch())

    def test_read_only_generation_store_uses_private_temporary_file(self):
        a = self._insert()
        directory = storage_dir(self.env)
        for denied in (errno.EROFS, errno.EACCES, errno.EPERM):
            with self.subTest(denied=denied):
                files = []

                def create(*args, **kwargs):
                    if 'dir' in kwargs:
                        self.assertEqual(directory, kwargs['dir'])
                        raise OSError(denied, 'read-only storage')
                    tmp = tempfile.TemporaryFile(*args, **kwargs)
                    files.append(tmp)
                    return tmp

                with patch('tempfile.tempdir', self.env.path), \
                        patch('trac.attachment_storage.TemporaryFile', create):
                    with a.open() as stream:
                        self.assertEqual(PAYLOAD, stream.read())
                        self.assertEqual(0, stream.seek(0))
                        if os.name == 'posix':
                            st = os.fstat(stream.fileno())
                            self.assertEqual(0, st.st_mode & 0o077)
                            self.assertEqual(0, st.st_nlink)
                    # Even when verification fails, no partial read stream
                    # or scratch data may survive the attempt.
                    damaged = self._fetch()
                    damaged._stored = replace(damaged._stored, sha256='0' * 64)
                    with self.assertRaisesRegex(TracError, 'checksum'):
                        damaged.open()
                    self.assertEqual(2, len(files))
                    self.assertTrue(all(stream.closed for stream in files))

    def test_read_scratch_does_not_redirect_other_failures(self):
        a = self._insert()
        with patch('trac.attachment_storage.TemporaryFile',
                   side_effect=OSError(errno.ENOSPC, 'no space')) as create:
            with self.assertRaises(OSError) as caught:
                a.open()
            self.assertEqual(errno.ENOSPC, caught.exception.errno)
            create.assert_called_once_with(prefix='read-',
                                           dir=storage_dir(self.env))
        # A permission error opening the attachment itself is not a
        # permission error creating scratch. Never retry it via fallback.
        denied = builtins.PermissionError(errno.EACCES, 'denied')
        with patch('trac.attachment_storage.TemporaryFile',
                   wraps=tempfile.TemporaryFile) as create, \
                patch('trac.attachment_storage.checked_open', side_effect=denied):
            with self.assertRaises(builtins.PermissionError):
                a.open()
            create.assert_called_once_with(prefix='read-',
                                           dir=storage_dir(self.env))

    def test_full_disk_is_not_reported_as_damaged_attachment(self):
        a = self._insert()

        class FullDisk(io.BytesIO):
            def write(self, data):
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

        output = FullDisk()
        with patch('trac.attachment_storage.TemporaryFile',
                   return_value=output):
            with self.assertRaises(OSError) as caught:
                a.open()
        self.assertEqual(errno.ENOSPC, caught.exception.errno)
        self.assertTrue(output.closed)
        self._assert_payload(self._fetch())
        # An attachment which is really damaged is still reported as such.
        with open(a.path, 'r+b') as f:
            f.seek(20)
            f.write(b'\0' * 20)
        with self.assertRaisesRegex(TracError, 'Could not decompress'):
            self._fetch().open()

    def _long_storage_names(self):
        if not hasattr(os, 'pathconf'):
            self.skipTest('needs the filesystem component limit')
        limit = os.pathconf(self.env.path, 'PC_NAME_MAX')
        if not 42 <= limit <= 255:
            self.skipTest('requires a bounded filesystem component limit')
        # Trac keeps the ASCII extension after its 40-byte digest. Both
        # original names fit the filesystem (and a VARCHAR(255) DB key).
        valid = '資料.' + 'a' * (limit - 41)
        return valid, valid + 'a'

    def test_legacy_path_limit_on_compressed_add_and_move(self):
        valid, invalid = self._long_storage_names()
        a = self._insert(valid)
        self.assertIsNotNone(a._stored)
        with self.assertRaisesRegex(TracError, 'too long'):
            self._insert(invalid)
        # The destination resource has no attachment directory yet.
        with self.assertRaisesRegex(TracError, 'too long'):
            a.move('wiki', 'Destination', invalid)
        self.assertEqual([valid], [row[0] for row in self.env.db_query(
            "SELECT filename FROM attachment")])
        self._command('decompress', '--apply')
        self._assert_payload(self._fetch(valid))

    def test_reverse_of_preexisting_unrepresentable_name(self):
        _valid, invalid = self._long_storage_names()
        a = self._insert()
        # Earlier versions of this branch could register a compressed row
        # without ever creating, or checking, its legacy pathname.
        with self.env.db_transaction as db:
            for table in ('attachment', 'attachment_storage'):
                db("UPDATE " + table + " SET filename=%s WHERE filename=%s",
                   (invalid, a.filename))
        for mode in ('--dry-run', '--apply'):
            with self.assertRaises(AdminCommandError):
                self._command('decompress', mode)
            self.assertEqual([], pending_journals(self.env))
        self._disable()
        original = self._fetch(invalid)
        with self.assertRaises(TracError):
            self._fetch(invalid)._replace(original, io.BytesIO(b'x'), 1)
        self.assertEqual([], pending_journals(self.env))
        self._assert_payload(original)
        original.move(new_filename='復旧.txt')
        self._command('decompress', '--apply')
        self._assert_payload(self._fetch('復旧.txt'))

    def test_recover_failed_reverse_with_overlong_legacy_basename(self):
        _valid, invalid = self._long_storage_names()
        a = self._insert()
        with self.env.db_transaction as db:
            for table in ('attachment', 'attachment_storage'):
                db("UPDATE " + table + " SET filename=%s WHERE filename=%s",
                   (invalid, a.filename))
        a = self._fetch(invalid)
        # Build the journal written by older code, before the OS refused
        # its attempt to install the plaintext. The DB still owns the zstd.
        before = a._storage_state()
        stage, _ = _plain_candidate(a)
        with patch('trac.attachment_storage.storage_path_exists',
                   return_value=False):
            change = StorageTransition(
                self.env, a.storage_key, before, [*before[:2], None, None, None],
                a.path, a.legacy_path, pending_new=stage)
        with self.assertRaises(OSError):
            change.publish_pending(offline=True)
        journal = Path(change.journal)
        original_record = journal.read_bytes()
        incomplete = json.loads(original_record)
        incomplete['old_identity'] = None
        journal.write_text(json.dumps(incomplete), encoding='utf-8')
        with self.assertRaises(AdminCommandError):
            self._command('recover', '--apply')
        self.assertTrue(os.path.isfile(stage))
        journal.write_bytes(original_record)
        self.assertIn('rolled back', self._command('recover', '--dry-run'))
        self.assertTrue(os.path.isfile(stage))
        self.assertTrue(os.path.isfile(change.journal))
        self.assertIn('rolled back', self._command('recover', '--apply'))
        self.assertFalse(os.path.lexists(stage))
        self.assertEqual([], pending_journals(self.env))
        self._assert_payload(self._fetch(invalid))

    def test_ignore_suffixes_and_real_zstd_original(self):
        encoded = zstd.compress(random.Random(7).randbytes(30000))
        with patch('trac.attachment_storage._write_generation',
                   side_effect=AssertionError('must not compress')):
            a = self._insert('ARCHIVE.tar.ZST', encoded)
            self.assertIsNone(a._stored)
            self._assert_payload(a, encoded)
            self._insert('something.WEBP')
            self._insert('presentation.pptx')
        self.env.config.set('attachment', 'compression_ignore_extensions',
                            ' .TaR.gZ, .ZIP, .zip, ,')
        a = self._insert('archive.TAR.GZ')
        self.assertIsNone(a._stored)
        a = self._insert('archive.zip.txt')
        self.assertIsNotNone(a._stored)
        self.env.config.set('attachment', 'compression_ignore_extensions', '')
        a = self._insert('text.zip')
        self.assertIsNotNone(a._stored)
        self._assert_payload(self._fetch('ARCHIVE.tar.ZST'), encoded)

    def test_images_are_compressed_by_default_if_smaller(self):
        def chunk(kind, data):
            return struct.pack('>I', len(data)) + kind + data + \
                   struct.pack('>I', zlib.crc32(kind + data))

        # Like a screenshot, saved with little effort: repeated rows.
        rows = (b'\0' + bytes(range(240)) * 4) * 200
        png = (b'\x89PNG\r\n\x1a\n' +
               chunk(b'IHDR', struct.pack('>IIBBBBB', 320, 200, 8, 2, 0, 0, 0)) +
               chunk(b'IDAT', zlib.compress(rows, 0)) + chunk(b'IEND', b''))
        for name in ('shot.png', 'shot.JPG', 'shot.jpeg', 'shot.gif'):
            with self.subTest(name=name):
                a = self._insert(name, png)
                self.assertIsNotNone(a._stored)
                self._assert_payload(self._fetch(name), png)
        req = self._req('/raw-attachment/wiki/Source/shot.png')
        module = AttachmentModule(self.env)
        self.assertTrue(module.match_request(req))
        self.assertRaises(RequestDone, module.process_request, req)
        self.assertEqual(png, req.response_sent.getvalue())
        self.assertTrue(req.headers_sent['Content-Type']
                        .startswith('image/png'))
        noise = random.Random(3).randbytes(100000)
        self.assertIsNone(self._insert('photo.jpg', noise)._stored)

    def test_dry_run_agrees_with_apply_on_the_allocation_unit(self):
        self._disable()
        # Smaller, but not by a whole block. Then smaller by many blocks.
        small = random.Random(5).randbytes(1500) + b'x' * 2000
        self.assertIsNone(self._insert('small.png', small)._stored)
        self._insert('large.png')
        unit = os.statvfs(self.env.attachments_dir).f_frsize \
               if hasattr(os, 'statvfs') else 0
        path = self._fetch('small.png').path
        if unit != 4096 or os.stat(path).st_blocks * 512 != unit:
            self.skipTest('requires allocation units of 4096 bytes')
        self._enable()
        for option in ('--dry-run', '--apply'):
            with self.subTest(option=option):
                output = self._command('compress', option)
                self.assertRegex(output, r"SKIP .*'small\.png'\): "
                                         r"no size reduction")
                self.assertRegex(output, r"(CANDIDATE|CONVERTED) "
                                         r".*'large\.png'\)")
        # An allocation unit unrelated to the size of the source, e.g. of a
        # network or a compressing filesystem, says nothing about the result.
        key = 'wiki', 'Source', 'small.png'
        with patch('os.fstatvfs', return_value=os.statvfs_result(
                (1 << 20, 1 << 20) + (0,) * 8)):
            self.assertLess(estimate_compressed_size(path, key, len(small), 1),
                            len(small))

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux xattrs')
    def test_xattr_allocation_is_counted_before_accepting_generation(self):
        self._disable()
        data = random.Random(0).randbytes(1450) + b'a' * 2250
        a = self._insert('写真.png', data)
        unit = os.statvfs(a.path).f_frsize
        before = os.stat(a.path)
        if unit != 4096 or before.st_blocks * 512 != unit:
            self.skipTest('requires one 4096-byte data block')
        attr = b'Q' * 3300
        try:
            os.setxattr(a.path, 'user.example', attr)
        except OSError as e:
            if e.errno in (errno.ENOTSUP, errno.E2BIG, errno.ENOSPC):
                self.skipTest('filesystem cannot store this xattr')
            raise
        if os.stat(a.path).st_blocks == before.st_blocks:
            self.skipTest('requires an external xattr block')
        self._enable()
        for mode in ('--dry-run', '--apply'):
            with self.subTest(mode=mode):
                self.assertIn('no size reduction', self._command('compress', mode))
                self.assertIsNone(self._fetch(a.filename)._stored)
        self._assert_payload(self._fetch(a.filename), data)
        self.assertEqual(attr, os.getxattr(self._fetch(a.filename).path,
                                          'user.example'))

    def test_incompressible_falls_back_without_generation(self):
        content = random.Random(19).randbytes(100000)
        a = self._insert(content=content)
        self.assertIsNone(a._stored)
        self._assert_payload(a, content)

    def test_staging_rejects_changed_source_without_copying_the_tail(self):
        # A local file grew between trac-admin's stat and the staged copy.
        stream = io.BytesIO(b'a' * 16384)
        a = Attachment(self.env, 'wiki', 'Source')
        with self.assertRaisesRegex(TracError, 'exceeds its recorded size'):
            a.insert('sample.txt', stream, 1024)
        self.assertEqual(1025, stream.tell())
        self.assertEqual([], list(Attachment.select(self.env, 'wiki', 'Source')))
        self.assertEqual([], [p for p in Path(self.env.attachments_dir).rglob('*')
                              if p.is_file()])

    def test_invalid_settings_and_size_mismatch_are_nonmutating(self):
        for key, value in (('compression_enabled', 'nonsense'),
                           ('compression_level', '0'),
                           ('compression_level', '23'),
                           ('compression_level', 'abc'),
                           ('compression_ignore_extensions', '*.zip'),
                           ('compression_ignore_extensions', '../x')):
            with self.subTest(key=key, value=value):
                self.env.config.set('attachment', key, value)
                with self.assertRaises(ConfigurationError):
                    self._insert()
                self.env.config.remove('attachment', key)
                self.assertEqual([], list(Attachment.select(
                    self.env, 'wiki', 'Source')))
        a = Attachment(self.env, 'wiki', 'Source')
        with self.assertRaises(TracError):
            a.insert('invalid.zip', io.BytesIO(b'123'), 4)
        self.assertEqual([], list(Attachment.select(self.env, 'wiki', 'Source')))

    def test_optional_zstd_missing_before_environment_mutation(self):
        real_import = builtins.__import__

        def no_zstd(name, *args, **kwargs):
            if name == 'compression' and 'zstd' in (args[2] if len(args)>2 else
                                                      kwargs.get('fromlist', ())):
                raise ImportError('no zstd')
            return real_import(name, *args, **kwargs)

        path = os.path.join(self.env.path, 'does-not-exist')
        with patch('builtins.__import__', side_effect=no_zstd):
            with self.assertRaises(TracError):
                Environment(path, create=True)
        self.assertFalse(os.path.exists(path))

    def test_raw_head_range_cache_and_xsendfile(self):
        self._insert()
        req = self._download(xsendfile=True)
        self.assertEqual(PAYLOAD, req.response_sent.getvalue())
        self.assertEqual(str(len(PAYLOAD)), req.headers_sent['Content-Length'])
        self.assertNotIn('X-Sendfile', req.headers_sent)
        self.assertEqual('attachment', req.headers_sent['Content-Disposition'])
        head = self._download('HEAD', xsendfile=True)
        self.assertEqual('', head.response_sent.getvalue().decode())
        self.assertEqual(req.headers_sent['Content-Length'],
                         head.headers_sent['Content-Length'])
        self.assertEqual(req.headers_sent['Last-Modified'],
                         head.headers_sent['Last-Modified'])
        part = self._download(headers={'Range': 'bytes=5-19'}, xsendfile=True)
        self.assertTrue(part.status_sent[0].startswith('206'))
        self.assertEqual(PAYLOAD[5:20], part.response_sent.getvalue())
        self.assertEqual('15', part.headers_sent['Content-Length'])
        multi = self._download(headers={'Range': 'bytes=0-3,40-45'})
        self.assertTrue(multi.status_sent[0].startswith('206'))
        self.assertIn(PAYLOAD[40:46], multi.response_sent.getvalue())
        self.assertEqual(len(multi.response_sent.getvalue()),
                         int(multi.headers_sent['Content-Length']))
        cache = self._download(headers={'If-Modified-Since':
                                        req.headers_sent['Last-Modified']})
        self.assertTrue(cache.status_sent[0].startswith('304'))
        not_modified = self._download(headers={'If-None-Match':
                                               req.headers_sent['ETag']})
        self.assertTrue(not_modified.status_sent[0].startswith('304'))

    def test_preview_zip_export_and_permissions_of_migrated_attachment(self):
        self._disable()
        self._insert()
        self._enable()
        self._command('compress', '--apply')
        module = AttachmentModule(self.env)
        req = self._req('/attachment/wiki/Source/data.txt')
        self.assertTrue(module.match_request(req))
        template, data = module.process_request(req)
        html = Chrome(self.env).render_template(req, template, data,
                                                {'fragment': True})
        self.assertIn(b'Some compressible text line.', html)
        req = self._req('/zip-attachment/wiki/Source/')
        self.assertTrue(module.match_request(req))
        with self.assertRaises(RequestDone):
            module.process_request(req)
        with zipfile.ZipFile(req.response_sent) as z:
            self.assertEqual(PAYLOAD, z.read('data.txt'))
        destination = os.path.join(self.env.path, 'export.txt')
        self._command('export', 'wiki:Source', 'data.txt', destination)
        self.assertEqual(PAYLOAD, Path(destination).read_bytes())
        PermissionSystem(self.env).revoke_permission('anonymous', 'WIKI_VIEW')
        denied = MockRequest(self.env,
                             path_info='/raw-attachment/wiki/Source/data.txt',
                             authname='anonymous')
        self.assertTrue(module.match_request(denied))
        with self.assertRaises(PermissionError):
            module.process_request(denied)

    def test_corrupt_compressed_payload_never_sent_as_success(self):
        a = self._insert()
        path = Path(a.path)
        data = path.read_bytes()
        path.write_bytes(data[:len(data) // 2])
        req = self._req('/raw-attachment/wiki/Source/data.txt')
        module = AttachmentModule(self.env)
        module.match_request(req)
        with self.assertRaises(TracError):
            module.process_request(req)
        self.assertEqual([], req.status_sent)
        # A ZIP list must also fail before sending HTTP 200.
        self._insert('healthy.txt', content=b'healthy')
        zip_request = self._req('/zip-attachment/wiki/Source/')
        module.match_request(zip_request)
        with self.assertRaises(TracError):
            module.process_request(zip_request)
        self.assertEqual([], zip_request.status_sent)

    def test_zip_list_fails_before_headers_for_missing_compressed_entry(self):
        self._insert('healthy.txt', content=b'plain')
        missing = self._insert('missing.txt')
        self.assertIsNotNone(missing._stored)
        os.unlink(missing.path)
        self._assert_missing_zip_rejected()

    def test_mixed_zip_fails_before_headers_for_missing_plain_entry(self):
        self._insert('healthy.txt')
        missing = self._insert('missing.txt', content=b'plain')
        self.assertIsNone(missing._stored)
        os.unlink(missing.path)
        self._assert_missing_zip_rejected()

    def test_mixed_zip_rejects_wrong_length_legacy_entry(self):
        self._insert('compressed.txt')
        plain = self._insert('plain.txt', content=b'plain')
        self.assertIsNone(plain._stored)
        for content in (b'', b'too long'):
            with self.subTest(content=content):
                Path(plain.path).write_bytes(content)
                req = self._req('/zip-attachment/wiki/Source/')
                module = AttachmentModule(self.env)
                self.assertTrue(module.match_request(req))
                with self.assertRaisesRegex(TracError, 'recorded size|size differs'):
                    module.process_request(req)
                self.assertEqual([], req.status_sent)
                self.assertEqual(b'', req.response_sent.getvalue())

    def test_legacy_zip_tolerates_wrong_recorded_size(self):
        self._disable()
        for name in ('bad.txt', 'good.txt'):
            self._insert(name)
        module = AttachmentModule(self.env)
        for size in (None, 0, len(PAYLOAD) - 1, len(PAYLOAD) + 1):
            with self.subTest(size=size):
                self.env.db_transaction(
                    "UPDATE attachment SET size=%s WHERE filename='bad.txt'",
                    (size,))
                req = self._req('/zip-attachment/wiki/Source/')
                self.assertTrue(module.match_request(req))
                with self.assertRaises(RequestDone):
                    module.process_request(req)
                with zipfile.ZipFile(req.response_sent) as archive:
                    self.assertEqual(['bad.txt', 'good.txt'],
                                     sorted(archive.namelist()))
                    self.assertEqual(PAYLOAD, archive.read('bad.txt'))

    def test_mixed_zip_rejects_wrong_size_before_compressed_entry(self):
        plain = self._insert('plain.txt', content=b'plain')
        self.assertIsNone(plain._stored)
        self.assertIsNotNone(self._insert('compressed.txt')._stored)
        with self.env.db_transaction as db:
            db("UPDATE attachment SET size=1, time=946684800000000 "
               "WHERE filename='plain.txt'")
        module = AttachmentModule(self.env)
        req = self._req('/zip-attachment/wiki/Source/')
        self.assertTrue(module.match_request(req))
        # Also when the list doesn't reveal the compressed entry in advance.
        attachments = list(Attachment.select(self.env, 'wiki', 'Source'))
        self.assertEqual('plain.txt', attachments[0].filename)
        attachments[1]._stored = None
        with patch.object(module, 'viewable_attachments',
                          return_value=attachments):
            with self.assertRaisesRegex(TracError, 'size differs'):
                module.process_request(req)
        self.assertEqual([], req.status_sent)

    def _assert_missing_zip_rejected(self):
        req = self._req('/zip-attachment/wiki/Source/')
        module = AttachmentModule(self.env)
        self.assertTrue(module.match_request(req))
        with self.assertRaises(ResourceNotFound):
            module.process_request(req)
        self.assertEqual([], req.status_sent)
        self.assertEqual(b'', req.response_sent.getvalue())

    def test_replace_formats_and_move_delete(self):
        a = self._insert()
        old_path = a.path
        self._disable()
        b = Attachment(self.env, 'wiki', 'Source')
        b.filename = a.filename
        b.description, b.author = 'new description', 'new author'
        b._replace(a, io.BytesIO(PAYLOAD), len(PAYLOAD))
        self.assertFalse(os.path.exists(old_path))
        plain = self._fetch()
        self.assertIsNone(plain._stored)
        self._assert_payload(plain)
        self._enable()
        c = Attachment(self.env, 'wiki', 'Source')
        c.filename = a.filename
        c.description, c.author = 'compressed again', 'new author'
        c._replace(plain, io.BytesIO(PAYLOAD), len(PAYLOAD))
        c = self._fetch()
        self.assertIsNotNone(c._stored)
        self.assertFalse(os.path.exists(c.legacy_path))
        generation = c.path
        with self.assertRaises(ValueError):
            with self.env.db_transaction:
                c.move('wiki', 'Destination', 'new.txt')
                raise ValueError('rollback')
        self._assert_payload(self._fetch())
        self._fetch().move('wiki', 'Destination', 'new.txt')
        moved = self._fetch('new.txt', 'Destination')
        self.assertEqual(generation, moved.path)
        self._assert_payload(moved)
        with self.assertRaises(ValueError):
            with self.env.db_transaction:
                moved.delete()
                raise ValueError('rollback')
        self._assert_payload(self._fetch('new.txt', 'Destination'))
        self._fetch('new.txt', 'Destination').delete()
        self.assertFalse(os.path.exists(generation))

    def test_exact_name_collision_does_not_rollback_callers_transaction(self):
        # A compressed attachment has no occupied legacy path; the DB key
        # alone detects the duplicate. A handled name conflict used to be
        # recoverable inside a caller's transaction.
        self._insert()
        with self.env.db_transaction as db:
            db("INSERT INTO " + db.quote('system') + " VALUES (%s,%s)",
               ('caller-marker', 'keep'))
            other = Attachment(self.env, 'wiki', 'Source')
            with self.assertRaisesRegex(TracError, 'unique name'):
                other.insert('data.txt', io.BytesIO(PAYLOAD), len(PAYLOAD),
                             exact_filename=True)
            second = self._insert(content=PAYLOAD * 2)
            self.assertEqual('data.2.txt', second.filename)
        self._assert_payload(self._fetch())
        self._assert_payload(self._fetch('data.2.txt'), PAYLOAD * 2)
        with self.env.db_query as db:
            self.assertEqual([('keep',)], db(
                "SELECT value FROM " + db.quote('system') + " WHERE name=%s",
                ('caller-marker',)))
        self.assertFalse(pending_journals(self.env))

    def _converted_listing(self, compressed):
        # A maintenance client can keep Attachment objects across sequential
        # operations in one environment; conversion preserves time and size.
        (self._enable if compressed else self._disable)()
        self._insert()
        self._insert('other.txt', PAYLOAD * 2)
        old = {a.filename: a for a in Attachment.select(self.env,
                                                        'wiki', 'Source')}
        self._enable()
        self._command('decompress' if compressed else 'compress', '--apply')
        self.assertEqual(old['data.txt'].date, self._fetch().date)
        self.assertNotEqual(old['data.txt']._stored, self._fetch()._stored)
        return old['data.txt']

    def _check_converted_edit(self, source_compressed, operation):
        stale = self._converted_listing(source_compressed)
        current = self._fetch()
        before = current._storage_state()
        def edit(a):
            if operation == 'move':
                a.move('wiki', 'Destination')
            elif operation == 'delete':
                a.delete()
            else:
                self._fetch()._replace(a, io.BytesIO(b'new'), 3)
        with self.assertRaises(TracError):
            edit(stale)
        self.assertEqual(before, self._fetch()._storage_state())
        self._assert_payload(self._fetch())
        self.assertEqual([], list(Attachment.select(self.env, 'wiki',
                                                    'Destination')))
        self.assertEqual([], pending_journals(self.env))
        edit(current)  # retry with the current representation
        if operation == 'move':
            self._assert_payload(self._fetch(parent='Destination'))
        elif operation == 'delete':
            self.assertFalse(os.path.exists(current.path))
            with self.assertRaises(ResourceNotFound):
                self._fetch()
        else:
            self._assert_payload(self._fetch(), b'new')
        self._assert_payload(self._fetch('other.txt'), PAYLOAD * 2)
        self.assertEqual([], pending_journals(self.env))

    def test_move_with_listing_before_compression(self):
        self._check_converted_edit(False, 'move')

    def test_delete_with_listing_before_compression(self):
        self._check_converted_edit(False, 'delete')

    def test_replace_with_listing_before_compression(self):
        self._check_converted_edit(False, 'replace')

    def test_move_with_listing_before_decompression(self):
        self._check_converted_edit(True, 'move')

    def test_delete_with_listing_before_decompression(self):
        self._check_converted_edit(True, 'delete')

    def test_replace_with_listing_before_decompression(self):
        self._check_converted_edit(True, 'replace')

    def test_insert_then_move_in_same_transaction(self):
        with self.env.db_transaction:
            a = self._insert()
            a.move('wiki', 'Destination', 'renamed.txt')
        moved = self._fetch('renamed.txt', 'Destination')
        self._assert_payload(moved)
        self.assertEqual([], pending_journals(self.env))
        self.assertFalse(os.path.exists(Attachment._get_path(
            self.env.attachments_dir, 'wiki', 'Source', 'data.txt')))

    def test_commit_result_lost_then_move_preserves_live_generation(self):
        with self._commit_error(True), self.assertRaises(OSError):
            self._insert()
        a = self._fetch()
        self._assert_payload(a)
        self.assertTrue(pending_journals(self.env))
        a.move('wiki', 'Destination', 'moved.txt')
        self._command('recover', '--dry-run')
        self._command('recover', '--apply')
        self._assert_payload(self._fetch('moved.txt', 'Destination'))
        self.assertEqual([], pending_journals(self.env))

    def test_recover_does_not_remove_live_plaintext_at_reused_name(self):
        # After successful cleanup of the original plaintext, a crash can
        # leave only the journal. The generation can move to another key
        # and the same content can legitimately be uploaded again as plain.
        with patch.object(StorageTransition, '_remove_journal'):
            a = self._insert()
        self.assertFalse(os.path.exists(a.legacy_path))
        a.move('wiki', 'Destination', 'moved.txt')
        self._disable()
        new = self._insert()
        self.assertEqual('data.txt', new.filename)
        self.assertIsNone(new._stored)
        self._command('recover', '--dry-run')
        self._command('recover', '--apply')
        self._assert_payload(self._fetch())
        self._assert_payload(self._fetch('moved.txt', 'Destination'))
        self.assertEqual([], pending_journals(self.env))

    def test_migration_dry_run_limited_resume_reverse_and_metadata(self):
        self._disable()
        a = self._insert()
        b = self._insert('another.txt')
        excluded = self._insert('archive.zip')
        before = self.env.db_query("SELECT * FROM attachment ORDER BY filename")
        self._enable()
        output = self._command('compress', '--dry-run')
        self.assertIn('CANDIDATE', output)
        self.assertIn('excluded', output)
        self.assertIn('estimated_payload_savings=', output)
        self.assertIn('measured_payload_savings=not measured', output)
        self.assertFalse(os.path.exists(storage_dir(self.env)))
        self.assertEqual(PAYLOAD, Path(a.path).read_bytes())
        self._command('compress', '--apply', '--limit', '1')
        self._command('compress', '--apply', '--limit', '1')
        self._command('compress', '--apply')
        self.assertEqual(before, self.env.db_query(
            "SELECT * FROM attachment ORDER BY filename"))
        for name in (a.filename,b.filename):
            self._assert_payload(self._fetch(name))
            self.assertIsNotNone(self._fetch(name)._stored)
        self.assertEqual(PAYLOAD, Path(excluded.path).read_bytes())
        self._command('decompress', '--apply')
        for name in (a.filename, b.filename, excluded.filename):
            a2 = self._fetch(name)
            self.assertIsNone(a2._stored)
            self.assertEqual(PAYLOAD, Path(a2.path).read_bytes())
        self.assertEqual([], pending_journals(self.env))

    def test_migration_summary_counts_actual_compression_candidates(self):
        random_bytes = random.Random(2026).randbytes(160 * 1024)
        self._disable()
        self._insert('compressible.txt')
        self._insert('incompressible.bin', random_bytes)
        self._insert('archive.zip')
        self._enable()

        dry = self._command('compress', '--dry-run')
        self.assertIn('scanned=3/3 eligible=1 converted=0 skipped=2 errors=0',
                      dry)
        applied = self._command('compress', '--apply')
        self.assertIn('scanned=3/3 eligible=1 converted=1 skipped=2 errors=0',
                      applied)
        self.assertIsNotNone(self._fetch('compressible.txt')._stored)
        self.assertIsNone(self._fetch('incompressible.bin')._stored)
        self._assert_payload(self._fetch('incompressible.bin'), random_bytes)
        self.assertIsNone(self._fetch('archive.zip')._stored)
        self._assert_payload(self._fetch('archive.zip'))

        repeated = self._command('compress', '--apply')
        self.assertIn('scanned=3/3 eligible=0 converted=0 skipped=3 errors=0',
                      repeated)

    def test_migration_rejects_existing_db_size_mismatch(self):
        self._disable()
        a = self._insert()
        self._enable()
        Path(a.path).write_bytes(b'x')
        before = self.env.db_query("SELECT * FROM attachment")
        for option in ('--dry-run', '--apply'):
            with self.assertRaises(AdminCommandError):
                self._command('compress', option)
            self.assertEqual(before, self.env.db_query("SELECT * FROM attachment"))
            self.assertEqual(b'x', Path(a.path).read_bytes())

    def test_reverse_interruption_before_db_switch_is_recoverable(self):
        a = self._insert()
        before = a._storage_state()
        stage, identity = _plain_candidate(a)
        after = [*before[:2], None, None, None]
        change = StorageTransition(self.env, a.storage_key, before, after,
                                   a.path, a.legacy_path, pending_new=stage)
        self.assertTrue(pending_journals(self.env))
        change.publish_pending(offline=True)  # crash before DB pointer switch
        self.assertEqual(PAYLOAD, Path(a.legacy_path).read_bytes())
        with self.assertRaises(AdminCommandError):
            self._command('decompress', '--apply')
        self._command('recover', '--dry-run')
        self.assertTrue(os.path.exists(a.legacy_path))
        self._command('recover', '--apply')
        self.assertFalse(os.path.exists(a.legacy_path))
        self._assert_payload(self._fetch())
        self._command('decompress', '--apply')
        self.assertEqual(PAYLOAD, Path(self._fetch().path).read_bytes())

    def test_rollback_failure_retains_generation_and_blocks_commit(self):
        with self.assertRaises(TracError):
            with self.env.db_transaction as db:
                a = self._insert()
                fail_once = True

                def fail_rollback(connection):
                    nonlocal fail_once
                    if fail_once:
                        fail_once = False
                        raise OSError('rollback response lost')
                    return connection.cnx.rollback()

                with patch.object(PooledConnection, 'rollback',
                                  fail_rollback, create=True):
                    with self.assertRaises(OSError):
                        db.rollback()
                self.assertTrue(os.path.exists(a.path))
                # Rollback is uncertain: retain the verified frame and
                # journal, not another plaintext copy at the legacy path.
                self.assertFalse(os.path.exists(a.legacy_path))
                self._assert_payload(a)
                self.assertTrue(pending_journals(self.env))
                # A caught rollback error must not allow automatic commit.
        self.assertEqual([], list(Attachment.select(self.env, 'wiki', 'Source')))
        self._command('recover', '--apply')
        self.assertFalse(os.path.exists(a.path))
        self.assertFalse(os.path.exists(a.legacy_path))

    def test_migration_rejects_redirected_parent(self):
        self._disable()
        a = self._insert()
        self._enable()
        parent = os.path.dirname(a.path)
        outside = os.path.join(self.env.path, 'external-fixture')
        os.rename(parent, outside)
        try:
            try:
                os.symlink(outside, parent, target_is_directory=True)
            except OSError:
                self.skipTest('directory symlink unsupported')
            before = self.env.db_query("SELECT * FROM attachment")
            with self.assertRaises(AdminCommandError):
                self._command('compress', '--apply')
            self.assertEqual(before, self.env.db_query("SELECT * FROM attachment"))
            self.assertEqual(PAYLOAD, Path(outside, os.path.basename(a.path)).read_bytes())
        finally:
            if os.path.islink(parent):
                os.unlink(parent)
            os.rename(outside, parent)

    def test_same_length_different_content_fails_checksum(self):
        a = self._insert()
        changed = b'z' + PAYLOAD[1:]
        encoded = zstd.compress(changed)
        Path(a.path).write_bytes(encoded)
        # Even if the stored compressed-size metadata agrees, the logical
        # SHA-256 must match the original attachment.
        self.env.db_transaction(
            "UPDATE attachment_storage SET stored_size=%s",
            (len(encoded),))
        with self.assertRaisesRegex(TracError, 'checksum mismatch'):
            self._fetch().open()

    def test_schema_upgrade_leaves_legacy_bytes_and_record_unchanged(self):
        path = os.path.join(self.env.path, 'old-schema')
        old = Environment(path, create=True)
        try:
            page = WikiPage(old, 'Legacy')
            page.text = 'fixture'
            page.save('tester', '')
            old.config.set('attachment', 'compression_enabled', 'false')
            a = Attachment(old, 'wiki', 'Legacy')
            a.insert('original.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
            file_path = a.path
            row = old.db_query("SELECT * FROM attachment")
            old.db_transaction("DROP TABLE attachment_storage")
            DatabaseManager(old).set_database_version(46)
        finally:
            old.shutdown()
        new = Environment(path)
        try:
            self.assertTrue(new.needs_upgrade())
            self.assertTrue(new.upgrade())
            self.assertEqual(row, new.db_query("SELECT * FROM attachment"))
            self.assertEqual([], new.db_query("SELECT * FROM attachment_storage"))
            a = Attachment(new, 'wiki', 'Legacy', 'original.txt')
            self.assertEqual(file_path, a.path)
            self.assertEqual(PAYLOAD, Path(a.path).read_bytes())
        finally:
            new.shutdown()

    def test_setup_participant_reads_attachments_across_db47(self):
        # Environment.upgrade checks every participant before running db47.
        # A later plugin upgrade runs on the new schema on the same env.
        directory = os.path.join(self.env.path, 'plugin-upgrade')
        env = Environment(directory, create=True)
        try:
            env.config.set('attachment', 'compression_enabled', 'false')
            a = Attachment(env, 'wiki', 'WikiStart')
            a.insert('old.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
            env.db_transaction('DROP TABLE attachment_storage')
            DatabaseManager(env).set_database_version(46)
        finally:
            env.shutdown()
        env = Environment(directory)
        try:
            def preflight():
                self.assertEqual(46, env.database_version)
                self._assert_payload(next(Attachment.select(
                    env, 'wiki', 'WikiStart')))
                self._assert_payload(Attachment(env, 'wiki', 'WikiStart',
                                                'old.txt'))
                return True

            def upgrade_plugin():
                env.config.set('attachment', 'compression_enabled', 'true')
                added = Attachment(env, 'wiki', 'WikiStart')
                added.insert('new.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
                fetched = Attachment(env, 'wiki', 'WikiStart', 'new.txt')
                self.assertIsNotNone(fetched._stored)
                self._assert_payload(fetched)
                for a in Attachment.select(env, 'wiki', 'WikiStart'):
                    self._assert_payload(a)

            plugin = SimpleNamespace(environment_needs_upgrade=preflight,
                                     upgrade_environment=upgrade_plugin)
            participants = [*env.setup_participants, plugin]
            with patch.object(Environment, 'setup_participants', participants):
                self.assertTrue(env.upgrade())
            # A corrupted v47 DB must not quietly fall back to legacy bytes.
            env.db_transaction('DROP TABLE attachment_storage')
            with self.assertRaises(env.db_exc.DatabaseError):
                Attachment(env, 'wiki', 'WikiStart', 'new.txt')
            with self.assertRaises(env.db_exc.DatabaseError):
                list(Attachment.select(env, 'wiki', 'WikiStart'))
        finally:
            env.shutdown()

    def test_foreign_journal_separators_and_invalid_stage(self):
        a = self._insert()
        stage, _ = _plain_candidate(a)
        state = a._storage_state()
        change = StorageTransition(self.env, a.storage_key, state,
                                   [*state[:2], None, None, None], a.path,
                                   a.legacy_path, pending_new=stage)
        journal = Path(change.journal)
        data = json.loads(journal.read_text(encoding='utf-8'))
        other_sep = '/' if os.sep == '\\' else '\\'
        for key in ('old_path', 'new_path', 'pending_new'):
            self.assertNotIn('\\', data[key])
            data[key] = data[key].replace('/', other_sep)
        original = data['pending_new']
        # Normalisation must not turn a different path into a valid stage.
        data['pending_new'] = ('unrelated' + other_sep + '..' + other_sep
                               + original)
        journal.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaises(AdminCommandError):
            self._command('recover', '--apply')
        self.assertTrue(journal.exists())
        self.assertTrue(os.path.exists(stage))
        data['pending_new'] = original
        journal.write_text(json.dumps(data), encoding='utf-8')
        self.assertIn('rolled back', self._command('recover', '--dry-run'))
        self.assertTrue(journal.exists())
        self.assertTrue(os.path.exists(stage))
        self.assertIn('rolled back', self._command('recover', '--apply'))
        self.assertFalse(journal.exists())
        self.assertFalse(os.path.exists(stage))
        self._assert_payload(self._fetch())

    def test_hotcopy_includes_pending_recovery(self):
        def reverse(env, a):
            stage, _ = _plain_candidate(a)
            before = a._storage_state()
            change = StorageTransition(env, a.storage_key, before,
                                       [*before[:2], None, None, None],
                                       a.path, a.legacy_path,
                                       pending_new=stage)
            change.publish_pending(offline=True)  # no database switch

        def reverse_staged(env, a):
            stage, _ = _plain_candidate(a)
            before = a._storage_state()
            StorageTransition(env, a.storage_key, before,
                              [*before[:2], None, None, None],
                              a.path, a.legacy_path, pending_new=stage)

        def insert(env, a):
            with patch.object(StorageTransition, 'finish'):
                Attachment(env, 'wiki', 'WikiStart').insert(
                    'new.txt', io.BytesIO(PAYLOAD * 2), len(PAYLOAD) * 2)

        def delete(env, a):
            with patch.object(StorageTransition, 'finish'):
                a.delete()

        for interrupt in (reverse, reverse_staged, insert, delete):
            with self.subTest(interrupt=interrupt.__name__):
                path = os.path.join(self.env.path, interrupt.__name__)
                backup = path + '-backup'
                env = Environment(path, create=True)
                try:
                    a = Attachment(env, 'wiki', 'WikiStart')
                    a.insert('old.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
                    interrupt(env, a)
                    self.assertEqual(1, len(pending_journals(env)))
                    err = io.StringIO()
                    with redirect_stdout(io.StringIO()), \
                            redirect_stderr(err), \
                            patch('time.monotonic', side_effect=[0, 9]):
                        self.assertEqual(0, AdminCommandManager(env)
                                            .execute_command('hotcopy',
                                                             backup))
                    self.assertIn('attachment recover', err.getvalue())
                finally:
                    env.shutdown()
                restored = Environment(backup)
                try:
                    with redirect_stdout(io.StringIO()):
                        for mode in ('--dry-run', '--apply'):
                            AdminCommandManager(restored).execute_command(
                                'attachment', 'recover', mode)
                    self.assertEqual([], pending_journals(restored))
                    names = {a.filename: a for a in Attachment.select(
                             restored, 'wiki', 'WikiStart')}
                    self.assertEqual({insert: {'old.txt', 'new.txt'},
                                      delete: set()}.get(interrupt,
                                                         {'old.txt'}),
                                     set(names))
                    for name, a in names.items():
                        self._assert_payload(
                            a, PAYLOAD * (2 if name == 'new.txt' else 1))
                    files = [p for p in
                             Path(restored.attachments_dir).rglob('*')
                             if p.is_file() and p.name != '.migration-lock']
                    self.assertEqual(len(names), len(files))
                finally:
                    restored.shutdown()

    def test_recover_in_copy_rejects_different_content(self):
        self._insert()
        a = self._fetch()
        stage, _ = _plain_candidate(a)
        before = a._storage_state()
        change = StorageTransition(self.env, a.storage_key, before,
                                   [*before[:2], None, None, None],
                                   a.path, a.legacy_path, pending_new=stage)
        change.publish_pending(offline=True)
        os.unlink(a.legacy_path)
        Path(a.legacy_path).write_bytes(b'x' * len(PAYLOAD))
        with self.assertRaises(AdminCommandError):
            self._command('recover', '--apply')
        self.assertEqual(1, len(pending_journals(self.env)))
        self.assertTrue(os.path.exists(a.legacy_path))
        self._assert_payload(self._fetch())

    def test_sqlite_writer_is_free_while_hotcopy_waits_for_journal(self):
        import sqlite3
        path = Path(self.env.path) / 'live'
        backup = Path(self.env.path) / 'backup'
        env = Environment(str(path), create=True)
        deferred = []
        completed = []

        def insert(name):
            with patch.object(StorageTransition, 'finish',
                              lambda change, outcome:
                                  deferred.append((change, outcome))):
                Attachment(env, 'wiki', 'WikiStart').insert(
                    name, io.BytesIO(PAYLOAD), len(PAYLOAD))

        try:
            insert('note.txt')

            def finish_while_waiting(delay):
                # This must succeed while hotcopy is waiting, not just
                # once it finishes or after sqlite3's busy timeout.
                cnx = sqlite3.connect(path / 'db' / 'trac.db', timeout=0)
                try:
                    cnx.execute('BEGIN IMMEDIATE')
                    cnx.rollback()
                finally:
                    cnx.close()
                change, outcome = deferred.pop()
                change.finish(outcome)
                completed.append(change.key[-1])
                if len(completed) == 1:
                    # A new journal appears before re-acquiring the lock.
                    insert('another.txt')

            with patch('trac.env.time.sleep', finish_while_waiting), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(0, AdminCommandManager(env)
                                 .execute_command('hotcopy', str(backup)))
            self.assertEqual(['note.txt', 'another.txt'], completed)
            self.assertEqual([], deferred)
            self.assertEqual([], pending_journals(env))
            restored = Environment(str(backup))
            try:
                self.assertEqual([], pending_journals(restored))
                for name in completed:
                    self._assert_payload(Attachment(restored, 'wiki',
                                                    'WikiStart', name))
            finally:
                restored.shutdown()
        finally:
            env.shutdown()

    def test_hotcopy_waits_for_cleanup_of_committed_upload(self):
        path = os.path.join(self.env.path, 'live')
        backup = os.path.join(self.env.path, 'backup')
        env = Environment(path, create=True)
        cleaning = threading.Event()
        finish = StorageTransition.finish

        def slow_finish(change, outcome):
            cleaning.set()
            time.sleep(0.5)
            finish(change, outcome)

        def upload():
            Attachment(env, 'wiki', 'WikiStart').insert(
                'data.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))

        try:
            thread = threading.Thread(target=upload)
            err = io.StringIO()
            with patch.object(StorageTransition, 'finish', slow_finish):
                thread.start()
                try:
                    self.assertTrue(cleaning.wait(10))
                    with redirect_stdout(io.StringIO()), redirect_stderr(err):
                        self.assertEqual(0, AdminCommandManager(env)
                                            .execute_command('hotcopy',
                                                             backup))
                finally:
                    thread.join()
            self.assertEqual('', err.getvalue())
        finally:
            env.shutdown()
        restored = Environment(backup)
        try:
            self.assertEqual([], pending_journals(restored))
            self._assert_payload(Attachment(restored, 'wiki', 'WikiStart',
                                            'data.txt'))
        finally:
            restored.shutdown()

    def test_fail_stop_fresh_compressed_insert(self):
        # Exercise the actual insert in a new process. An exception unwinds
        # context managers and cannot model a crash leaving staging behind.
        child = """
import io, os, sys
from unittest.mock import patch
from trac.env import Environment
from trac.attachment import Attachment
from trac.attachment_storage import StorageTransition, storage_dir
env = Environment(sys.argv[1])
when = sys.argv[2]
original_init, rename = StorageTransition.__init__, os.rename
def init(*args, **kwargs):
    if when == 'before-journal':
        os._exit(77)
    original_init(*args, **kwargs)
def move(source, target):
    publication = (os.path.dirname(target) == storage_dir(env) and
                   target.endswith('.zst'))
    if publication and when == 'before-frame':
        os._exit(77)
    rename(source, target)
    if publication and when == 'after-frame':
        os._exit(77)
def finish(change, outcome):
    if when == 'after-commit' and outcome == 'committed':
        os._exit(77)
with patch.object(StorageTransition, '__init__', init), \
        patch('os.rename', move), patch.object(StorageTransition, 'finish', finish):
    a = Attachment(env, 'wiki', 'WikiStart')
    content = b'test payload' * 8192
    a.insert('sample.txt', io.BytesIO(content), len(content), exact_filename=True)
"""
        content = b'test payload' * 8192
        for when in ('before-journal', 'before-frame', 'after-frame',
                     'after-commit'):
            with self.subTest(when=when):
                path = os.path.join(self.env.path, when)
                Environment(path, create=True).shutdown()
                process = subprocess.run([sys.executable, '-c', child, path, when],
                                         capture_output=True, timeout=30)
                self.assertEqual(77, process.returncode, process.stderr)
                env = Environment(path)
                try:
                    admin = AdminCommandManager(env)
                    args = env, 'wiki', 'WikiStart'
                    legacy = Attachment._get_path(env.attachments_dir,
                                                  *args[1:], 'sample.txt')
                    self.assertFalse(os.path.lexists(legacy))
                    self.assertEqual(int(when != 'before-journal'),
                                     len(pending_journals(env)))
                    self.assertEqual(int(when in ('after-frame', 'after-commit')),
                                     len(list(Path(storage_dir(env)).glob('*.zst'))))
                    if when == 'before-journal':
                        backup = path + '-backup'
                        with redirect_stdout(io.StringIO()):
                            self.assertEqual(0, admin.execute_command('hotcopy',
                                                                      backup))
                        copied = Path(backup, 'files', 'attachments')
                        self.assertFalse(any(p.is_file() for p in
                                             copied.rglob('*')))
                    for mode in ('--dry-run', '--apply', '--apply'):
                        with redirect_stdout(io.StringIO()):
                            admin.execute_command('attachment', 'recover', mode)
                    self.assertEqual([], pending_journals(env))
                    if when != 'after-commit':
                        self.assertEqual([], list(Attachment.select(*args)))
                        self.assertEqual([], list(Path(storage_dir(env)).glob('*.zst')))
                        a = Attachment(*args)
                        a.insert('sample.txt', io.BytesIO(content), len(content),
                                 exact_filename=True)
                    self._assert_payload(Attachment(*args, 'sample.txt'), content)
                finally:
                    env.shutdown()

    def test_fail_stop_replacement_before_journal_excludes_new_bytes(self):
        child = """
import io, os, sys
from unittest.mock import patch
from trac.env import Environment
from trac.attachment import Attachment
from trac.attachment_storage import StorageTransition
env = Environment(sys.argv[1])
a = Attachment(env, 'wiki', 'WikiStart', 'sample.txt')
content = b'new submitted text' * int(sys.argv[2])
with patch.object(StorageTransition, '__init__', lambda *a, **kw: os._exit(77)):
    Attachment(env, a.resource)._replace(a, io.BytesIO(content), len(content))
"""
        for repeats in (1, 8192):
            with self.subTest(repeats=repeats):
                path = os.path.join(self.env.path, str(repeats))
                env = Environment(path, create=True)
                try:
                    original = Attachment(env, 'wiki', 'WikiStart')
                    original.insert('sample.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
                    old_frame = Path(original.path).name
                finally:
                    env.shutdown()
                process = subprocess.run([sys.executable, '-c', child,
                                          path, str(repeats)],
                                         capture_output=True, timeout=30)
                self.assertEqual(77, process.returncode, process.stderr)
                env = Environment(path)
                try:
                    old = Attachment(env, 'wiki', 'WikiStart', 'sample.txt')
                    self._assert_payload(old)
                    self.assertEqual([], pending_journals(env))
                    backup = path + '-copy'
                    with redirect_stdout(io.StringIO()):
                        self.assertEqual(0, AdminCommandManager(env)
                                         .execute_command('hotcopy', backup))
                    files = Path(backup, 'files', 'attachments').rglob('*')
                    self.assertEqual([old_frame], [p.name for p in files
                                                   if p.is_file()])
                finally:
                    env.shutdown()

    def test_migration_checks_free_space_on_destination_volume(self):
        from trac import attachment_migration
        self._disable()
        plain = self._insert()
        self._enable()
        destination = storage_dir(self.env)
        def enough_only_on_store(path):
            return SimpleNamespace(free=10**9 if path == destination else 0)
        with patch.object(attachment_migration.shutil, 'disk_usage',
                          side_effect=enough_only_on_store):
            self._command('compress', '--apply')
        a = self._fetch()
        self.assertIsNotNone(a._stored)
        def full_only_on_legacy_volume(path):
            return SimpleNamespace(free=0 if path == os.path.dirname(plain.path)
                                   else 10**9)
        with patch.object(attachment_migration.shutil, 'disk_usage',
                          side_effect=full_only_on_legacy_volume), \
                self.assertRaises(AdminCommandError):
            self._command('decompress', '--apply')
        self._assert_payload(self._fetch())
        self.assertEqual(a._stored, self._fetch()._stored)
        a.move('wiki', 'Destination')
        self.assertFalse(os.path.isdir(os.path.dirname(a.legacy_path)))
        self._command('decompress', '--apply')
        self._assert_payload(self._fetch(parent='Destination'))

    def test_plain_zip_does_not_treat_io_errors_as_missing_files(self):
        self._insert('a.txt', content=b'a')
        b = self._insert('b.txt', content=b'b')
        module = AttachmentModule(self.env)
        def read(path, *args, **kwargs):
            if path == b.path:
                raise OSError(errno.EIO, 'temporary I/O error')
            return builtins.open(path, *args, **kwargs)
        req = self._req('/zip-attachment/wiki/Source/')
        self.assertTrue(module.match_request(req))
        with patch('trac.attachment.open', read, create=True), \
                self.assertRaises(OSError) as cm:
            module.process_request(req)
        self.assertEqual(errno.EIO, cm.exception.errno)
        self.assertEqual([], req.status_sent)
        self.assertEqual(b'', req.response_sent.getvalue())
        # Preserve legacy behaviour for an actually absent plain attachment.
        os.unlink(b.path)
        req = self._req('/zip-attachment/wiki/Source/')
        self.assertTrue(module.match_request(req))
        with self.assertRaises(RequestDone):
            module.process_request(req)
        with zipfile.ZipFile(io.BytesIO(req.response_sent.getvalue())) as z:
            self.assertEqual(['a.txt'], z.namelist())

    def test_fail_stop_reverse_and_hotcopy(self):
        path = os.path.join(self.env.path, 'persistent-fixture')
        persistent = Environment(path, create=True)
        try:
            page = WikiPage(persistent, 'TestPage')
            page.text = 'fixture'
            page.save('tester', '')
            a = Attachment(persistent, 'wiki', 'TestPage')
            a.insert('data.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
            self.assertIsNotNone(a._stored)
            backup = os.path.join(self.env.path, 'copied-fixture')
            with redirect_stdout(io.StringIO()):
                AdminCommandManager(persistent).execute_command('hotcopy', backup)
            restored = Environment(backup)
            try:
                with Attachment(restored, 'wiki', 'TestPage', 'data.txt').open() as f:
                    self.assertEqual(PAYLOAD, f.read())
            finally:
                restored.shutdown()
        finally:
            persistent.shutdown()
        code = """
import os,sys
from trac.env import Environment
from trac.attachment import Attachment
from trac.attachment_storage import StorageTransition
from trac.attachment_migration import _plain_candidate
env=Environment(sys.argv[1])
a=Attachment(env,'wiki','TestPage','data.txt')
stage, identity = _plain_candidate(a)
before=a._storage_state()
change=StorageTransition(env,a.storage_key,before,[*before[:2],None,None,None],
                         a.path,a.legacy_path,pending_new=stage)
change.publish_pending(offline=True)
os._exit(23)
"""
        result = subprocess.run([sys.executable, '-c', code, path],
                                capture_output=True, timeout=30)
        self.assertEqual(23, result.returncode, result.stderr)
        reopened = Environment(path)
        try:
            a = Attachment(reopened, 'wiki', 'TestPage', 'data.txt')
            self.assertTrue(os.path.exists(a.legacy_path))
            with a.open() as f:
                self.assertEqual(PAYLOAD, f.read())
            with redirect_stdout(io.StringIO()):
                recover(reopened, ('--dry-run',))
                recover(reopened, ('--apply',))
                convert(reopened, True, ('--apply',))
            a = Attachment(reopened, 'wiki', 'TestPage', 'data.txt')
            self.assertIsNone(a._stored)
            self.assertEqual(PAYLOAD, Path(a.path).read_bytes())
        finally:
            reopened.shutdown()

    def test_redirected_migration_output_preserves_unencodable_names(self):
        self._disable()
        names = ('01-監査📝.txt', '02-記録.txt')
        for name in names:
            self._insert(name)
        self._enable()

        def run(command, mode, encoding):
            with io.TextIOWrapper(io.BytesIO(), encoding=encoding) as out:
                with redirect_stdout(out):
                    AdminCommandManager(self.env).execute_command(
                        'attachment', command, mode)
                # The report must already be flushed for redirected output.
                return out.buffer.getvalue().decode(encoding)

        for command, mode, expected in (
                ('compress', '--dry-run', 'CANDIDATE'),
                ('compress', '--apply', 'CONVERTED'),
                ('compress', '--apply', 'SKIP'),
                ('decompress', '--apply', 'CONVERTED')):
            report = run(command, mode, 'cp932')
            self.assertIn(expected + ' ', report)
            self.assertIn(r'01-監査\U0001f4dd.txt', report)
            self.assertIn(names[1], report)
            self.assertIn('scanned=2/2', report)
            self.assertIn('errors=0', report)
            for name in names:
                self._assert_payload(self._fetch(name))
        self.assertIn(names[0], run('compress', '--dry-run', 'utf-8'))

    def test_redirected_recovery_output_preserves_unencodable_names(self):
        attachment = self._insert('notes.txt')
        directory = storage_dir(self.env)
        name = UPLOAD_PREFIX + '監査📝'
        os.mkdir(os.path.join(directory, name))
        with io.TextIOWrapper(io.BytesIO(), encoding='cp932') as out:
            with redirect_stdout(out):
                recover(self.env, ('--dry-run',))
            report = out.buffer.getvalue().decode('cp932')
        self.assertIn(r'監査\U0001f4dd', report)
        self.assertTrue(os.path.isdir(os.path.join(directory, name)))
        self._assert_payload(attachment)

    def test_redirected_migration_output_survives_a_killed_process(self):
        path = os.path.join(self.env.path, 'killed')
        env = Environment(path, create=True)
        try:
            page = WikiPage(env, 'TestPage')
            page.text = 'page'
            page.save('tester', 'fixture')
            env.config.set('attachment', 'compression_enabled', 'false')
            for name in ('a.txt', 'b.txt'):
                Attachment(env, 'wiki', 'TestPage').insert(
                    name, io.BytesIO(PAYLOAD), len(PAYLOAD))
        finally:
            env.shutdown()
        code = """
import os,sys
from trac import attachment_migration as migration
from trac.env import Environment
compress = migration.compress_candidate
def stop_at_second(env, path, key, *args):
    if key[2] == 'b.txt':
        os._exit(23)  # like a signal: buffered output is lost
    return compress(env, path, key, *args)
migration.compress_candidate = stop_at_second
migration.convert(Environment(sys.argv[1]), False, ('--apply',))
"""
        result = subprocess.run([sys.executable, '-c', code, path],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(23, result.returncode, result.stderr)
        self.assertRegex(result.stdout, r"(?m)^CONVERTED .*'a\.txt'\)")

    def test_same_size_migration_hash_mismatch_keeps_original(self):
        self._disable()
        a = self._insert()
        self._enable()
        before = row_state(self.env, a.storage_key)
        # File bytes are altered after compression but before validation.
        with patch('trac.attachment_storage.decode',
                   side_effect=TracError('checksum mismatch')):
            with self.assertRaises(AdminCommandError):
                self._command('compress', '--apply')
        self.assertEqual(before, row_state(self.env, a.storage_key))
        self.assertEqual(SHA, plain_hash(a.path,a.size))
        self.assertEqual([], pending_journals(self.env))

    def _replace(self, content):
        original = self._fetch()
        replacement = self._fetch()
        replacement.author = 'replacer'
        replacement._replace(original, io.BytesIO(content), len(content))

    def _storage_files(self):
        return sorted(name for name in os.listdir(storage_dir(self.env))
                      if name != '.migration-lock')

    def test_retry_after_failed_commit_of_insert(self):
        with self._commit_error(False), self.assertRaises(OSError):
            self._insert()
        self.assertEqual([], self._storage_files())
        self._insert()
        self._assert_payload(self._fetch())
        self.assertEqual([], pending_journals(self.env))

    def test_retry_after_failed_commit_of_replacement(self):
        self._insert()
        for content in (PAYLOAD * 2, b'small'):  # compressed, plain
            with self.subTest(size=len(content)):
                before = self._fetch()
                with self._commit_error(False), self.assertRaises(TracError):
                    self._replace(content)
                self.assertEqual(before._storage_state(),
                                 self._fetch()._storage_state())
                self._assert_payload(self._fetch(),
                                     PAYLOAD if content == PAYLOAD * 2
                                     else PAYLOAD * 2)
                self.assertEqual([], pending_journals(self.env))
                self._replace(content)
                self._assert_payload(self._fetch(), content)
                self.assertEqual([], pending_journals(self.env))

    def test_retry_after_failed_commit_of_delete(self):
        a = self._insert()
        with self._commit_error(False), self.assertRaises(OSError):
            a.delete()
        self._assert_payload(self._fetch())
        self.assertEqual([], pending_journals(self.env))
        self._fetch().delete()
        self.assertEqual([], self._storage_files())

    def test_replacement_stored_despite_commit_error_is_retained(self):
        self._insert()
        with self._commit_error(True), self.assertRaises(TracError):
            self._replace(PAYLOAD * 2)
        self._assert_payload(self._fetch(), PAYLOAD * 2)
        self.assertEqual(1, len(pending_journals(self.env)))
        self._command('recover', '--apply')
        self._assert_payload(self._fetch(), PAYLOAD * 2)
        self.assertEqual([], pending_journals(self.env))

    def test_delete_and_insert_same_name_in_one_transaction(self):
        old = self._insert()
        with self.env.db_transaction:
            old.delete()
            self._insert(content=PAYLOAD * 2)
        self._assert_payload(self._fetch(), PAYLOAD * 2)
        self.assertEqual([os.path.basename(self._fetch().path)],
                         self._storage_files())

    def test_insert_and_delete_in_one_transaction(self):
        with self.env.db_transaction:
            a = self._insert()
            a.delete()
        self.assertEqual([], self._storage_files())
        self.assertFalse(os.path.exists(a.legacy_path))

    def test_recover_deletion_after_name_is_reused(self):
        old = self._insert()
        with patch.object(StorageTransition, 'finish'):  # crash after commit
            old.delete()
        self._insert(content=PAYLOAD * 2)
        self.assertEqual(1, len(pending_journals(self.env)))
        self._command('recover', '--apply')
        self.assertEqual([], pending_journals(self.env))
        self.assertFalse(os.path.exists(old.path))
        self._assert_payload(self._fetch(), PAYLOAD * 2)

    def test_recover_with_changed_device_number(self):
        a = self._insert()
        with patch.object(StorageTransition, 'finish'):
            a.delete()
        journal, = pending_journals(self.env)
        data = json.loads(Path(journal).read_text(encoding='utf-8'))
        data['old_identity'][0] += 1
        Path(journal).write_text(json.dumps(data), encoding='utf-8')
        self._command('recover', '--apply')
        self.assertEqual([], self._storage_files())

    def test_recover_on_case_insensitive_file_system(self):
        # On Windows, normcase() folds the path of the environment and
        # realpath() returns the names as stored on the disk.
        a = self._insert()
        with patch.object(StorageTransition, 'finish'):
            a.delete()
        realpath = os.path.realpath
        with patch('os.path.realpath',
                   lambda path, **kwargs: realpath(path, **kwargs).upper()), \
                patch('os.path.normcase', lambda path: path.lower()):
            self._command('recover', '--apply')
        self.assertEqual([], pending_journals(self.env))
        self.assertEqual([], self._storage_files())

    def test_missing_payload_is_reported_as_not_found(self):
        a = self._insert()
        os.unlink(a.path)
        with self.assertRaises(ResourceNotFound):
            a.open()

    @staticmethod
    @contextmanager
    def _junction(link, target):
        """Create a directory junction, or something which looks like one:
        not a symbolic link for `islink`, but resolved by `realpath`.
        """
        if os.name == 'nt':
            subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J',
                            str(link), str(target)], check=True,
                           capture_output=True)
            yield
            return
        link.symlink_to(target)
        location = os.path.realpath(link.parent), link.name
        islink, isjunction = os.path.islink, os.path.isjunction

        def is_link(path):
            parent, name = os.path.split(os.path.abspath(os.fsdecode(path)))
            return (os.path.realpath(parent), name) == location

        with patch('os.path.islink', lambda path:
                   islink(path) and not is_link(path)), \
                patch('os.path.isjunction', lambda path:
                      is_link(path) or isjunction(path)):
            yield

    def _hotcopy_junction(self, env, dest):
        import sqlite3
        errors = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(errors):
            rc = AdminCommandManager(env).execute_command('hotcopy', str(dest))
        self.assertTrue((dest / 'conf' / 'trac.ini').is_file())
        with closing(sqlite3.connect((dest / 'db' / 'trac.db').as_uri() +
                                     '?mode=ro', uri=True)) as db:
            self.assertGreater(db.execute('SELECT count(*) FROM wiki')
                               .fetchone()[0], 0)
        return rc, errors.getvalue()

    def test_hotcopy_copies_files_below_junction(self):
        base = Path(self.env.path)
        src, dst, volume = base / 'live', base / 'copy', base / 'volume'
        env = Environment(str(src), create=True)
        try:
            volume.mkdir()
            shutil.rmtree(src / 'files', ignore_errors=True)
            with self._junction(src / 'files', volume):
                a = Attachment(env, 'wiki', 'WikiStart')
                a.insert('data.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
                self.assertTrue(Path(a.path).is_relative_to(volume))
                # Its recovery records are also part of the copy.
                with patch.object(StorageTransition, 'finish'):
                    Attachment(env, 'wiki', 'WikiStart').insert(
                        'pending.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
                with patch('time.monotonic', side_effect=[0, 9]):
                    rc, errors = self._hotcopy_junction(env, dst)
                a.delete()
            self.assertEqual(0, rc, errors)
            self.assertIn('recovery is pending', errors)
            self.assertFalse(os.path.islink(dst / 'files'))
            restored = Environment(str(dst))
            try:
                self.assertEqual(1, len(pending_journals(restored)))
                for name in ('data.txt', 'pending.txt'):
                    self._assert_payload(Attachment(restored, 'wiki',
                                                    'WikiStart', name))
            finally:
                restored.shutdown()
        finally:
            env.shutdown()

    def test_hotcopy_accepts_case_only_sqlite_spelling(self):
        root = Path(self.env.path)
        src, dst = root / 'live', root / 'copy'
        env = Environment(str(src), create=True)
        try:
            env.config.set('trac', 'database', 'sqlite:DB/Trac.DB')
            env.config.save()
            canonical = src / 'db' / 'trac.db'
            configured = src / 'DB' / 'Trac.DB'
            if os.name == 'nt' and configured.exists():
                # Exercise the user-facing command on a case-insensitive FS.
                with redirect_stdout(io.StringIO()):
                    rc = AdminCommandManager(env).execute_command(
                        'hotcopy', str(dst))
                self.assertEqual(0, rc)
                restored = Environment(str(dst))
                try:
                    page = WikiPage(restored, 'CopyOnly')
                    page.text = 'local'
                    page.save('tester', 'restore')
                    self.assertFalse(WikiPage(env, 'CopyOnly').exists)
                finally:
                    restored.shutdown()
            else:
                # Only emulate the filesystem's spelling for the preflight.
                realpath = os.path.realpath

                def disk_spelling(path, *args, **kwargs):
                    if os.fspath(path) == str(configured):
                        return str(canonical)
                    return realpath(path, *args, **kwargs)

                def fold(path):
                    return os.fspath(path).lower()

                with patch('os.path.realpath', disk_spelling), \
                        patch('os.path.normcase', fold):
                    admin = EnvironmentAdmin(env)
                    skip, relative = admin._sqlite_hotcopy_paths(False)
                self.assertEqual(os.path.join('db', 'trac.db'), relative)
                self.assertIn(str(canonical) + '-wal', skip)
        finally:
            env.shutdown()

    def test_hotcopy_rejects_case_only_sqlite_symlink(self):
        src = Path(self.env.path) / 'live'
        env = Environment(str(src), create=True)
        try:
            alias = src / 'db' / 'Trac.DB'
            if alias.exists():
                self.skipTest('case-sensitive directory required')
            try:
                alias.symlink_to('trac.db')
            except OSError as e:
                if getattr(e, 'winerror', None) != 1314:
                    raise
                self.skipTest('symlink creation privilege unavailable')
            env.config.set('trac', 'database', 'sqlite:db/Trac.DB')
            with patch('os.path.normcase', lambda p: os.fspath(p).lower()):
                with self.assertRaisesRegex(AdminCommandError, '--no-database'):
                    EnvironmentAdmin(env)._sqlite_hotcopy_paths(False)
        finally:
            env.shutdown()

    def test_hotcopy_warns_if_copied_config_would_open_source_sqlite(self):
        import sqlite3
        root = Path(self.env.path)
        for kind in ('absolute', 'parent'):
            with self.subTest(kind=kind):
                src, dst = root / ('live-' + kind), root / ('copy-' + kind)
                db_rel = 'db/trac.db'
                db_path = (src / db_rel if kind == 'absolute' else
                           Path('..') / src.name / db_rel)
                uri = 'sqlite:' + db_path.as_posix() + '?journal_mode=wal'
                env = Environment(str(src), create=True)
                try:
                    env.config.set('trac', 'database', uri)
                    env.config.save()
                    config = (src / 'conf/trac.ini').read_bytes()
                    errors = io.StringIO()
                    with redirect_stderr(errors), redirect_stdout(io.StringIO()):
                        rc = AdminCommandManager(env).execute_command(
                            'hotcopy', str(dst))
                    self.assertEqual(1, rc)
                    self.assertIn('[trac] database', errors.getvalue())
                    self.assertIn(db_rel, errors.getvalue().replace(os.sep, '/'))
                    self.assertEqual(config, (dst / 'conf/trac.ini').read_bytes())
                    self.assertEqual(config, (src / 'conf/trac.ini').read_bytes())
                    with closing(sqlite3.connect(
                            (dst / db_rel).as_uri() + '?mode=ro', uri=True)) as db:
                        self.assertGreater(db.execute(
                            'SELECT count(*) FROM wiki').fetchone()[0], 0)
                    local = Configuration(str(dst / 'conf/trac.ini'))
                    local.set('trac', 'database',
                              'sqlite:db/trac.db?journal_mode=wal')
                    local.save()
                    restored = Environment(str(dst))
                    try:
                        page = WikiPage(restored, 'CopyOnly')
                        page.text = 'not on the source'
                        page.save('tester', 'restore test')
                        self.assertFalse(WikiPage(env, 'CopyOnly').exists)
                        self.assertTrue(WikiPage(restored, 'CopyOnly').exists)
                    finally:
                        restored.shutdown()
                finally:
                    env.shutdown()

    def test_hotcopy_checks_database_in_copied_inherited_config(self):
        import sqlite3
        root = Path(self.env.path)
        live, restore = root / 'live', root / 'restore'
        live.mkdir()
        restore.mkdir()
        src = live / 'project'
        uri = 'sqlite:db/site.db?journal_mode=wal'
        env = Environment(str(src), create=True,
                          options=[('trac', 'database', uri)])
        try:
            env.config.remove('trac', 'database')
            env.config.set('inherit', 'file', '../../shared.ini')
            (live / 'shared.ini').write_text('[trac]\ndatabase = ' + uri)
            env.config.save()
            env.config.parse_if_needed(force=True)
            cases = [('original', 'sqlite:' + (src / 'db/site.db').as_posix()),
                     ('other', 'sqlite:db/elsewhere.db'), ('default', None),
                     ('backend', 'postgres://user:secret@example.test/db'),
                     ('invalid', 'sqlite:'), ('malformed', ''), ('same', uri)]
            for label, restored_uri in cases:
                with self.subTest(label=label):
                    parent = restore / 'shared.ini'
                    if restored_uri is None:
                        parent.unlink(missing_ok=True)
                    elif label == 'malformed':
                        parent.write_text('not an ini file: secret')
                    else:
                        parent.write_text('[trac]\ndatabase = ' + restored_uri)
                    dst = restore / label
                    stderr = io.StringIO()
                    with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
                        rc = AdminCommandManager(env).execute_command(
                            'hotcopy', str(dst))
                    self.assertEqual(0 if label == 'same' else 1, rc)
                    if rc:
                        self.assertIn('[trac] database', stderr.getvalue())
                    self.assertNotIn('secret', stderr.getvalue())
                    with closing(sqlite3.connect(
                            (dst / 'db/site.db').as_uri() + '?mode=ro',
                            uri=True)) as db:
                        self.assertGreater(db.execute(
                            'SELECT count(*) FROM wiki').fetchone()[0], 0)
        finally:
            env.shutdown()

    def test_hotcopy_sqlite_junction_alias_omits_live_database(self):
        import sqlite3
        base = Path(self.env.path)
        src = base / 'live'
        env = Environment(str(src), create=True, options=[
            ('trac', 'database', 'sqlite:db/trac.db?journal_mode=wal')])
        try:
            directory = src / 'db'
            (directory / 'readme').write_text('keep')
            (src / 'other').mkdir()
            (src / 'other' / 'trac.db').write_bytes(b'unrelated')
            with self._junction(src / 'alias', directory):
                for name, opts in [('snapshot', ()),
                                   ('files', ('--no-database',))]:
                    with self.subTest(name=name):
                        dest = base / name
                        with redirect_stdout(io.StringIO()):
                            rc = AdminCommandManager(env).execute_command(
                                'hotcopy', str(dest), *opts)
                        self.assertEqual(0, rc)
                        self.assertEqual(['readme'], sorted(
                            f.name for f in (dest / 'alias').iterdir()))
                        other = dest / 'other' / 'trac.db'
                        self.assertEqual(b'unrelated', other.read_bytes())
                        snapshot = dest / 'db' / 'trac.db'
                        if opts:
                            self.assertFalse(snapshot.exists())
                        else:
                            with closing(sqlite3.connect(
                                    snapshot.as_uri() + '?mode=ro',
                                    uri=True)) as db:
                                self.assertGreater(db.execute(
                                    'SELECT count(*) FROM wiki').fetchone()[0],
                                    0)
        finally:
            env.shutdown()

    def test_file_only_hotcopy_omits_external_sqlite_through_junction(self):
        base = Path(self.env.path)
        src, dest, volume = base / 'live', base / 'copy', base / 'volume'
        volume.mkdir()
        path = volume / 'external.db'
        env = Environment(str(src), create=True, options=[
            ('trac', 'database', 'sqlite:db/trac.db?journal_mode=wal')])
        env.shutdown()
        live = src / 'db' / 'trac.db'
        live.rename(path)
        try:
            live.symlink_to(path)
        except OSError:
            if os.name != 'nt':
                raise
            self.skipTest('file symlink creation unavailable')
        env = Environment(str(src))
        try:
            env.db_transaction("INSERT INTO system VALUES (%s,%s)",
                               ('hotcopy-marker', 'committed'))
            # SQLite doesn't resolve the link for the WAL file on Windows.
            self.assertTrue(any(os.path.exists(str(p) + '-wal')
                                for p in (path, live)))
            (volume / 'readme').write_bytes(b'keep')
            with self._junction(src / 'alias', volume), \
                    redirect_stdout(io.StringIO()):
                rc = AdminCommandManager(env).execute_command(
                    'hotcopy', str(dest), '--no-database')
            self.assertEqual(0, rc)
            self.assertEqual([], list((dest / 'db').glob('trac.db*')))
            self.assertEqual(['readme'], sorted(
                f.name for f in (dest / 'alias').iterdir()))
        finally:
            env.shutdown()

    def test_hotcopy_omits_cyclic_junction(self):
        base = Path(self.env.path)
        for kind in ('environment', 'above', 'indirect', 'copy', 'in-copy'):
            with self.subTest(kind=kind):
                src, dst = base / kind / 'live', base / kind / 'to' / 'copy'
                dst.parent.mkdir(parents=True)
                env = Environment(str(src), create=True)
                try:
                    link = src / 'htdocs' / 'linked'
                    target = {'environment': src, 'above': base,
                              'copy': dst.parent,
                              'in-copy': dst / 'htdocs'}.get(kind)
                    omitted = link
                    if kind == 'indirect':
                        # The first one is copied, but not its way back.
                        target = base / kind / 'other'
                        target.mkdir()
                        (target / 'file').write_bytes(b'copied')
                        omitted = link / 'back'
                        with self._junction(link, target), \
                                self._junction(target / 'back',
                                               src / 'htdocs'):
                            rc, errors = self._hotcopy_junction(env, dst)
                        self.assertEqual(b'copied', (dst / 'htdocs' / 'linked' /
                                                     'file').read_bytes())
                    else:
                        with self._junction(link, target):
                            rc, errors = self._hotcopy_junction(env, dst)
                    self.assertEqual(1, rc)
                    self.assertIn('  %s\n' % omitted, errors)
                    self.assertFalse(os.path.lexists(
                        dst / omitted.relative_to(src)))
                finally:
                    env.shutdown()

    def test_hotcopy_dumps_external_db_if_db_directory_is_a_junction(self):
        base = Path(self.env.path)
        src, dst, volume = base / 'live', base / 'copy', base / 'volume'
        env = Environment(str(src), create=True)
        try:
            # A SQLite transaction supplies the test lock; use a stub
            # file-producing dump in place of the external DB client.
            with env.db_transaction:
                if os.name == 'nt':
                    self.skipTest('cannot rename an open database')
                (src / 'db').rename(volume)
                with self._junction(src / 'db', volume), \
                        patch.object(env, 'backup',
                                     side_effect=self._dump_fixture), \
                        redirect_stdout(io.StringIO()):
                    env.config.set('trac', 'database', 'postgres:///fixture')
                    rc = AdminCommandManager(env).execute_command('hotcopy',
                                                                  str(dst))
            name = 'postgres-db-backup.sql.gz'
            self.assertEqual(0, rc)
            self.assertEqual(b'dump', (dst / 'db' / name).read_bytes())
            self.assertFalse((volume / name).exists())
        finally:
            env.shutdown()

    def test_move_onto_compressed_attachment(self):
        self._insert()
        a = self._insert('other.txt', b'plain')
        with self.assertRaisesRegex(TracError, 'already exists'):
            a.move(new_filename='data.txt')
        self._assert_payload(self._fetch())
        self._assert_payload(self._fetch('other.txt'), b'plain')

    def test_replace_legacy_attachment_with_wrong_recorded_size(self):
        self._disable()
        self._insert()
        self.env.db_transaction("UPDATE attachment SET size=1")
        self._enable()
        self._replace(PAYLOAD * 2)
        self._assert_payload(self._fetch(), PAYLOAD * 2)
        self.assertEqual([], pending_journals(self.env))

    def test_stale_storage_record_is_not_adopted(self):
        self._insert()
        self.env.db_transaction("DELETE FROM attachment")
        self._insert(content=b'plain')
        self._assert_payload(self._fetch(), b'plain')

    def test_symlinked_resource_directory_keeps_plain_storage(self):
        outside = os.path.join(self.env.path, 'outside')
        os.mkdir(outside)
        os.makedirs(self.env.attachments_dir, exist_ok=True)
        try:
            os.symlink(outside, os.path.join(self.env.attachments_dir, 'wiki'),
                       target_is_directory=True)
        except OSError:
            self.skipTest('directory symlink unsupported')
        self._insert()
        self.assertIsNone(self._fetch()._stored)
        self._assert_payload(self._fetch())
        self._replace(PAYLOAD * 2)
        self._assert_payload(self._fetch(), PAYLOAD * 2)
        self._fetch().delete()

    def test_migration_continues_past_rejected_attachment(self):
        self._disable()
        missing = self._insert('a.txt')
        self._insert('b.txt')
        os.unlink(missing.path)
        self._enable()
        with self.assertRaises(AdminCommandError):
            self._command('compress', '--apply')
        self.assertIsNone(self._fetch('a.txt')._stored)
        self.assertIsNotNone(self._fetch('b.txt')._stored)
        self._assert_payload(self._fetch('b.txt'))

    def test_migration_stops_after_failed_conversion(self):
        self._disable()
        self._insert('a.txt')
        self._insert('b.txt')
        self._enable()
        with patch('trac.attachment_migration._switch',
                   side_effect=OSError('disk error')) as switch, \
                self.assertRaises(AdminCommandError):
            self._command('compress', '--apply')
        self.assertEqual(1, switch.call_count)

    def _set_test_acl(self, path):
        # Linux POSIX ACL xattr version 2. The mode's group bits (r--)
        # are the mask, not the owning group's actual permissions (---).
        entries = [(1, 6, 0xffffffff), (2, 4, 65534), (4, 0, 0xffffffff),
                   (16, 4, 0xffffffff), (32, 0, 0xffffffff)]
        acl = struct.pack('<I', 2) + b''.join(struct.pack('<HHI', *entry)
                                             for entry in entries)
        try:
            os.setxattr(path, 'system.posix_acl_access', acl)
            os.setxattr(path, 'user.project', b'sample')
        except OSError as exc:
            if exc.errno == errno.ENOTSUP:
                self.skipTest('test filesystem does not support ACLs or xattrs')
            raise
        return acl

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux POSIX ACL')
    def test_migration_and_replace_preserve_acl_and_user_attributes(self):
        self._disable()
        original = self._insert()
        acl = self._set_test_acl(original.path)

        def assert_access():
            path = self._fetch().path
            self.assertEqual(0o640, stat.S_IMODE(os.lstat(path).st_mode))
            self.assertEqual(acl, os.getxattr(path, 'system.posix_acl_access'))
            self.assertEqual(b'sample', os.getxattr(path, 'user.project'))

        self._enable()
        self._command('compress', '--apply')
        self.assertIsNotNone(self._fetch()._stored)
        assert_access()
        self._replace(PAYLOAD * 2)
        assert_access()
        self._command('decompress', '--apply')
        self.assertIsNone(self._fetch()._stored)
        assert_access()
        self._assert_payload(self._fetch(), PAYLOAD * 2)
        self._disable()
        self._replace(PAYLOAD)
        assert_access()

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux POSIX ACL')
    def test_acl_transfer_failure_keeps_legacy_record_and_original(self):
        self._disable()
        original = self._insert()
        acl = self._set_test_acl(original.path)
        self._enable()
        with patch('trac.attachment_storage.os.setxattr',
                   side_effect=OSError(errno.EPERM, 'cannot copy attribute')):
            with self.assertRaises(AdminCommandError):
                self._command('compress', '--apply')
        self.assertIsNone(self._fetch()._stored)
        self._assert_payload(self._fetch())
        self.assertEqual(acl, os.getxattr(original.path, 'system.posix_acl_access'))
        self.assertEqual([], pending_journals(self.env))

    def test_compress_preserves_zero_allocated_sparse_file(self):
        self._disable()
        a = self._insert(content=b'\0' * len(PAYLOAD))
        with open(a.path, 'wb') as stream:
            stream.truncate(a.size)
        if getattr(os.stat(a.path), 'st_blocks', None) != 0:
            self.skipTest('Filesystem does not expose zero allocated blocks')
        self._enable()
        for mode in ('--dry-run', '--apply'):
            output = self._command('compress', mode)
            self.assertIn('no size reduction', output)
            self.assertNotIn('CANDIDATE', output)
        self.assertIsNone(self._fetch()._stored)
        self.assertEqual(0, os.stat(a.path).st_blocks)
        self._assert_payload(self._fetch(), b'\0' * len(PAYLOAD))

    def test_dry_run_skips_incompressible_attachment(self):
        self._disable()
        self._insert('random.bin', random.Random(1).randbytes(50000))
        self._enable()
        output = self._command('compress', '--dry-run')
        self.assertIn('no size reduction', output)
        self.assertNotIn('CANDIDATE', output)

    def _require_exchange(self):
        one, two = (Path(self.env.path, f'exchange-{i}') for i in (1, 2))
        one.touch()
        two.touch()
        try:
            exchange_files(one, two)
        except OSError as e:
            if e.errno not in (errno.EINVAL, errno.ENOTSUP, errno.ENOSYS):
                raise
            self.skipTest('atomic name exchange not supported here')
        finally:
            one.unlink()
            two.unlink()

    def _foreign_owner(self, path):
        """Report `path` as owned by a user the process can't chown to."""
        chown = os.chown
        inode, uid = os.lstat(path).st_ino, os.getuid() + 1

        def fake(function):
            def wrapper(*args, **kwargs):
                info = function(*args, **kwargs)
                if info.st_ino != inode:
                    return info
                values = {name: getattr(info, name) for name in dir(info)
                          if name.startswith('st_')}
                return SimpleNamespace(**{**values, 'st_uid': uid})
            return wrapper

        def fake_chown(p, user, group, **kwargs):
            if user == uid:
                raise builtins.PermissionError(errno.EPERM, 'not permitted')
            return chown(p, user, group, **kwargs)

        return patch.multiple(os, lstat=fake(os.lstat),
                              fstat=fake(os.fstat), chown=fake_chown)

    def _label_by_directory(self):
        listxattr, getxattr = os.listxattr, os.getxattr

        def fake_getxattr(path, name, **kwargs):
            if name == 'security.selinux':
                return b'storage' if '.zstd-storage' in path else b'files'
            return getxattr(path, name, **kwargs)

        return patch.multiple(
            os, getxattr=fake_getxattr,
            listxattr=lambda path, **kwargs:
                listxattr(path, **kwargs) + ['security.selinux'])

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux attributes')
    def test_filesystem_without_extended_attributes(self):
        with patch('os.listxattr', side_effect=OSError(
                errno.ENOTSUP, 'not supported')):
            self.assertIsNotNone(self._insert()._stored)
            self._replace(PAYLOAD * 2)
            self._command('decompress', '--apply')
            self.assertIsNone(self._fetch()._stored)
            self._disable()
            self._replace(PAYLOAD * 3)
            self._enable()
            self._command('compress', '--apply')
        self.assertIsNotNone(self._fetch()._stored)
        self._assert_payload(self._fetch(), PAYLOAD * 3)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux attributes')
    def test_unreadable_attributes_are_not_treated_as_absent(self):
        self._disable()
        self._insert()
        self._enable()
        with patch('os.listxattr', side_effect=builtins.PermissionError(
                errno.EACCES, 'denied')), \
                self.assertRaises(AdminCommandError):
            self._command('compress', '--apply')
        self.assertIsNone(self._fetch()._stored)
        self._assert_payload(self._fetch())

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux attributes')
    def test_new_upload_falls_back_if_source_or_final_xattr_read_is_denied(self):
        listxattr = os.listxattr
        for step in ('source', 'verify'):
            calls = []
            def list_attrs(path, **kwargs):
                calls.append(path)
                # preserve_access reads the source, the new file, and
                # the new file again to verify its effective attributes.
                if len(calls) == (1 if step == 'source' else 3):
                    raise builtins.PermissionError(errno.EACCES, 'denied')
                return listxattr(path, **kwargs)
            with self.subTest(step=step):
                with patch('os.listxattr', list_attrs):
                    a = self._insert('new-%s.txt' % step)
                self.assertIsNone(a._stored)
                self._assert_payload(self._fetch(a.filename))
                self.assertEqual([], os.listdir(storage_dir(self.env)))

    @unittest.skipUnless(hasattr(os, 'chown'), 'POSIX ownership')
    def test_replace_attachment_of_another_owner(self):
        for compress in (False, True):
            with self.subTest(compress=compress):
                name = 'data-%s.txt' % compress
                self._disable()
                path = self._insert(name).path
                os.chmod(path, 0o640)
                if compress:
                    self._enable()
                with self._foreign_owner(path):
                    original = self._fetch(name)
                    self._fetch(name)._replace(
                        original, io.BytesIO(PAYLOAD * 2), len(PAYLOAD) * 2)
                a = self._fetch(name)
                self.assertEqual(compress, a._stored is not None)
                self.assertEqual(0o640, stat.S_IMODE(os.lstat(a.path).st_mode))
                self._assert_payload(a, PAYLOAD * 2)
                self.assertEqual([], pending_journals(self.env))

    @unittest.skipUnless(hasattr(os, 'chown'), 'POSIX ownership')
    def test_plain_replace_of_another_owner_without_hard_link(self):
        self._require_exchange()
        # Linux with fs.protected_hardlinks denies linking such a file.
        self._disable()
        path = self._insert().path
        os.chmod(path, 0o640)
        denied = builtins.PermissionError(errno.EPERM, 'no links')
        with self._foreign_owner(path), patch('os.link', side_effect=denied):
            with self._commit_error(False), self.assertRaises(TracError):
                self._replace(PAYLOAD * 2)
        self._assert_payload(self._fetch())
        self.assertEqual(0o640, stat.S_IMODE(os.lstat(path).st_mode))
        with self._foreign_owner(path), patch('os.link', side_effect=denied):
            self._replace(PAYLOAD * 2)
        self._assert_payload(self._fetch(), PAYLOAD * 2)
        self.assertEqual(0o640, stat.S_IMODE(os.lstat(path).st_mode))

    @unittest.skipUnless(hasattr(os, 'chown'), 'POSIX ownership')
    def test_plain_foreign_inode_restored_after_failed_commit(self):
        self._require_exchange()
        self._disable()
        path = self._insert().path
        prior = stat_identity(path)
        with self._foreign_owner(path), patch('os.link', side_effect=OSError(
                errno.EPERM, 'protected hardlinks')), self._commit_error(False):
            with self.assertRaises(TracError):
                self._replace(PAYLOAD * 2)
            self.assertEqual(prior, stat_identity(path))
        self._assert_payload(self._fetch())

    @unittest.skipUnless(hasattr(os, 'chown'), 'POSIX ownership')
    def test_plain_foreign_inode_not_switched_without_safe_backup(self):
        self._disable()
        path = self._insert().path
        prior = stat_identity(path)
        with self._foreign_owner(path), patch('os.link', side_effect=OSError(
                errno.EPERM, 'protected hardlinks')), patch(
                'trac.attachment.exchange_files', side_effect=OSError(
                    errno.ENOTSUP, 'not supported')):
            with self.assertRaises(TracError):
                self._replace(PAYLOAD * 2)
            self.assertEqual(prior, stat_identity(path))
        self._assert_payload(self._fetch())
        self.assertFalse(any(Path(path).parent.glob('.replace-*')))

    @unittest.skipUnless(hasattr(os, 'chown'), 'POSIX ownership')
    def test_lost_foreign_exchange_retains_original_and_committed_upload(self):
        self._require_exchange()
        self._disable()
        path = self._insert().path
        prior = stat_identity(path)
        with self._foreign_owner(path), patch('os.link', side_effect=OSError(
                errno.EPERM, 'protected hardlinks')), self._commit_error(True):
            with self.assertRaises(TracError):
                self._replace(PAYLOAD * 2)
        self._assert_payload(self._fetch(), PAYLOAD * 2)
        recovery, = Path(path).parent.glob('.replace-*')
        self.assertEqual(PAYLOAD, (recovery / 'original').read_bytes())
        self.assertEqual(prior, stat_identity(recovery / 'new'))
        manifest = json.loads((recovery / 'metadata.json').read_bytes())
        self.assertEqual(list(prior), manifest['exchange_original'])

    @unittest.skipUnless(hasattr(os, 'chown'), 'POSIX ownership')
    def test_migration_refuses_attachment_of_another_owner(self):
        self._disable()
        path = self._insert().path
        self._enable()
        with self._foreign_owner(path), self.assertRaises(AdminCommandError):
            self._command('compress', '--apply')
        self.assertIsNone(self._fetch()._stored)
        self._assert_payload(self._fetch())

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux attributes')
    def test_upload_with_different_security_label(self):
        with self._label_by_directory():
            self.assertIsNone(self._insert()._stored)
            self._replace(PAYLOAD * 2)
            self.assertIsNone(self._fetch()._stored)
            with self.assertRaises(AdminCommandError):
                self._command('compress', '--apply')
        self._assert_payload(self._fetch(), PAYLOAD * 2)
        self.assertEqual([], [name for name in
                              os.listdir(storage_dir(self.env))
                              if name != '.migration-lock'])

    @unittest.skipIf(os.name == 'nt', 'symbolic links')
    def test_hotcopy_reports_nonportable_attachment_links(self):
        import sqlite3
        base = Path(self.env.path)
        for kind in ('external-absolute', 'external-relative',
                     'internal-absolute', 'nested-chain'):
            with self.subTest(kind=kind):
                source, backup = base / kind, base / (kind + '-backup')
                env = Environment(str(source), create=True)
                try:
                    if kind == 'nested-chain':
                        attachments = source / 'files' / 'attachments'
                        attachments.mkdir(parents=True)
                        (source / 'alias').symlink_to(base)
                        (attachments / 'wiki').symlink_to('../../alias')
                    else:
                        target = (source if kind == 'internal-absolute'
                                  else base) / (kind + '-storage')
                        target.mkdir()
                        (source / 'files').symlink_to(
                            os.path.relpath(target, source)
                            if kind == 'external-relative' else target)
                        a = Attachment(env, 'wiki', 'WikiStart')
                        a.insert('real.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
                        self.assertIsNotNone(a._stored)
                    # The rest is backed up, but it isn't a success.
                    errors = io.StringIO()
                    with redirect_stdout(io.StringIO()), \
                            redirect_stderr(errors):
                        self.assertEqual(1, AdminCommandManager(env)
                                         .execute_command('hotcopy',
                                                          str(backup)))
                    link = backup / ('files/attachments/wiki'
                                     if kind == 'nested-chain' else 'files')
                    self.assertIn('  %s\n' % link, errors.getvalue())
                    self.assertTrue(link.is_symlink())
                    with closing(sqlite3.connect(backup / 'db' /
                                                 'trac.db')) as db:
                        self.assertEqual(
                            [(0 if kind == 'nested-chain' else 1,)],
                            db.execute("SELECT COUNT(*) FROM attachment")
                              .fetchall())
                finally:
                    env.shutdown()

    def _assert_partial_hotcopy(self, env, dest, reason):
        import sqlite3
        env.db_transaction("INSERT INTO system (name,value) VALUES (%s,%s)",
                           ('hotcopy-marker', 'preserved'))
        errors = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(errors):
            self.assertEqual(1, AdminCommandManager(env)
                             .execute_command('hotcopy', str(dest)))
        self.assertIn(reason, errors.getvalue())
        self.assertTrue((dest / 'conf' / 'trac.ini').is_file())
        db_uri = (dest / 'db' / 'trac.db').as_uri() + '?mode=ro'
        with closing(sqlite3.connect(db_uri, uri=True)) as db:
            self.assertEqual(('preserved',), db.execute(
                "SELECT value FROM system WHERE name = 'hotcopy-marker'"
            ).fetchone())
        return errors.getvalue()

    @unittest.skipIf(os.name == 'nt', 'symbolic links')
    def test_hotcopy_keeps_database_when_recovery_store_is_linked(self):
        base = Path(self.env.path)
        for internal in (False, True):
            with self.subTest(internal=internal):
                name = 'internal' if internal else 'external'
                source = base / name
                dest = base / (name + '-backup')
                env = Environment(str(source), create=True)
                try:
                    root = Path(env.attachments_dir)
                    root.mkdir(parents=True)
                    target = (root if internal else base) / 'store'
                    target.mkdir()
                    (root / '.zstd-storage').symlink_to(
                        'store' if internal else target)
                    self._assert_partial_hotcopy(env, dest,
                                                 'could not be checked')
                    self.assertTrue((dest / 'files' / 'attachments' /
                                     '.zstd-storage').is_symlink())
                finally:
                    env.shutdown()

    def test_hotcopy_keeps_database_when_recovery_list_fails(self):
        base = Path(self.env.path)
        env = Environment(str(base / 'live'), create=True)
        try:
            with patch('trac.attachment_storage.pending_journals',
                       side_effect=OSError(errno.EACCES, 'no listing')):
                self._assert_partial_hotcopy(env, base / 'backup',
                                             'no listing')
        finally:
            env.shutdown()

    @unittest.skipIf(os.name == 'nt', 'symbolic links')
    def test_hotcopy_external_db_dump_stays_in_backup(self):
        base = Path(self.env.path)
        for backend in ('postgres', 'mysql'):
            for kind in ('directory', 'file'):
                with self.subTest(backend=backend, kind=kind):
                    name = backend + '-' + kind
                    source, dest = base / name, base / (name + '-backup')
                    live = Environment(str(source), create=True)
                    outside = base / (name + '-outside')
                    outside.mkdir()
                    filename = backend + '-db-backup.sql'
                    if backend == 'postgres':
                        filename += '.gz'
                    sentinel = outside / filename
                    sentinel.write_bytes(b'previous dump')
                    try:
                        with live.db_transaction:
                            live.config.set('trac', 'database',
                                            backend + ':///fixture')
                            if kind == 'directory':
                                (source / 'db').rename(source / 'old-db')
                                (source / 'db').symlink_to(outside)
                            else:
                                (source / 'db' / filename).symlink_to(
                                    outside / filename)
                            errors = io.StringIO()
                            with patch.object(live, 'backup', side_effect=
                                              self._dump_fixture) as backup, \
                                    redirect_stdout(io.StringIO()), \
                                    redirect_stderr(errors):
                                rc = AdminCommandManager(live).execute_command(
                                    'hotcopy', str(dest))
                            backup.assert_called_once()
                            target = Path(backup.call_args.args[0]).parent / filename
                            self.assertEqual(b'previous dump', sentinel.read_bytes())
                            self.assertEqual(b'dump', target.read_bytes())
                            self.assertTrue(target.resolve()
                                            .is_relative_to(dest))
                            self.assertFalse(target.is_symlink())
                            self.assertEqual(filename, target.name)
                            self.assertIn(str(target), errors.getvalue())
                            self.assertEqual(1, rc)
                    finally:
                        live.shutdown()

    def test_hotcopy_keeps_database_when_one_attachment_tree_fails(self):
        base = Path(self.env.path)
        env = Environment(str(base / 'live'), create=True)
        try:
            blocked = Path(env.attachments_dir) / 'wiki' / 'nested'
            blocked.mkdir(parents=True)
            listdir = os.listdir

            def fail_one_directory(path):
                if os.fsdecode(path) == str(blocked):
                    raise OSError(errno.EACCES, 'cannot list directory')
                return listdir(path)

            with patch('os.listdir', fail_one_directory):
                result = self._assert_partial_hotcopy(env, base / 'backup',
                                                      str(blocked))
            self.assertEqual(1, result.count('cannot list directory'))
        finally:
            env.shutdown()

    @unittest.skipIf(os.name == 'nt', 'symbolic links')
    def test_hotcopy_reports_external_link_even_after_copy_error(self):
        base = Path(self.env.path)
        env = Environment(str(base / 'live'), create=True)
        try:
            dest = base / 'backup'
            external = base / 'outside'
            external.mkdir()
            tree = Path(env.attachments_dir)
            tree.mkdir(parents=True)
            (tree / 'external').symlink_to(external)
            bad = Path(env.path) / 'htdocs' / 'bad-file'
            bad.write_bytes(b'not readable')
            copy2 = shutil.copy2

            def fail_one_file(src, dst):
                if os.fsdecode(src) == str(bad):
                    raise OSError(errno.EACCES, 'cannot copy file')
                return copy2(src, dst)

            with patch('shutil.copy2', fail_one_file):
                result = self._assert_partial_hotcopy(env, dest,
                                                      'cannot copy file')
            self.assertIn(str(dest / 'files' / 'attachments' / 'external'),
                          result)
        finally:
            env.shutdown()

    @unittest.skipIf(os.name == 'nt', 'symbolic links')
    def test_relocated_relative_attachment_links_and_recovery_are_independent(self):
        base = Path(self.env.path)
        source, backup = base / 'live', base / 'backup'
        env = Environment(str(source), create=True)
        try:
            (source / 'storage').mkdir()
            (source / 'files').symlink_to('storage')
            with patch.object(StorageTransition, 'finish'):
                a = Attachment(env, 'wiki', 'WikiStart')
                a.insert('old.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), \
                    patch('time.monotonic', side_effect=[0, 9]):
                self.assertEqual(0, AdminCommandManager(env)
                                 .execute_command('hotcopy', str(backup)))
            restored = Environment(str(backup))
            try:
                b = Attachment(restored, 'wiki', 'WikiStart', 'old.txt')
                self.assertFalse(os.path.samefile(a.path, b.path))
                with redirect_stdout(io.StringIO()):
                    AdminCommandManager(restored).execute_command(
                        'attachment', 'recover', '--apply')
                self.assertEqual([], pending_journals(restored))
                self.assertEqual(1, len(pending_journals(env)))
                a.delete()
                self._assert_payload(b)
            finally:
                restored.shutdown()
        finally:
            env.shutdown()

    @unittest.skipIf(os.name == 'nt', 'symbolic links')
    def test_hotcopy_reports_link_redirected_while_copying(self):
        from trac.util import copytree
        base = Path(self.env.path)
        source, backup = base / 'live', base / 'backup'
        env = Environment(str(source), create=True)
        try:
            attachments = source / 'files' / 'attachments'
            attachments.mkdir(parents=True)
            (attachments / 'target').mkdir()
            link = attachments / 'wiki'
            link.symlink_to('target')

            def redirect(*args, **kwargs):
                link.unlink()
                link.symlink_to(base)
                return copytree(*args, **kwargs)

            errors = io.StringIO()
            with patch('trac.env.copytree', redirect), \
                    redirect_stdout(io.StringIO()), redirect_stderr(errors):
                self.assertEqual(1, AdminCommandManager(env)
                                 .execute_command('hotcopy', str(backup)))
            self.assertIn(str(backup / 'files' / 'attachments' / 'wiki'),
                          errors.getvalue())
        finally:
            env.shutdown()

    @unittest.skipIf(os.name == 'nt', 'symbolic links')
    def test_hotcopy_skips_scratch_through_symlinked_environment(self):
        path = os.path.join(self.env.path, 'live')
        Environment(path, create=True).shutdown()
        link = os.path.join(self.env.path, 'link')
        os.symlink(path, link)
        env = Environment(link)
        try:
            a = Attachment(env, 'wiki', 'WikiStart')
            a.insert('old.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
            for directory in (storage_dir(env), os.path.dirname(a.legacy_path)):
                Path(directory, UPLOAD_PREFIX + 'x').write_bytes(b'scratch')
            backup = os.path.join(self.env.path, 'backup')
            with redirect_stdout(io.StringIO()):
                AdminCommandManager(env).execute_command('hotcopy', backup)
        finally:
            env.shutdown()
        self.assertEqual([], list(Path(backup).rglob(UPLOAD_PREFIX + '*')))
        self.assertEqual(1, len(list(Path(backup).rglob('*.zst'))))

    def test_hotcopy_skips_content_of_attachment_being_read(self):
        path = os.path.join(self.env.path, 'live')
        backup = os.path.join(self.env.path, 'backup')
        env = Environment(path, create=True)
        try:
            a = Attachment(env, 'wiki', 'WikiStart')
            a.insert('data.txt', io.BytesIO(PAYLOAD), len(PAYLOAD))
            unrelated = os.path.join(env.path, 'files', 'read-me')
            Path(unrelated).write_bytes(b'not a scratch file')
            # The scratch file always has a name on Windows. Elsewhere it
            # only has one briefly, if at all.
            with patch('trac.attachment_storage.TemporaryFile',
                       tempfile.NamedTemporaryFile), \
                    a.open() as stream:
                self.assertEqual(
                    1, len(list(Path(storage_dir(env)).glob('read-*'))))
                with redirect_stdout(io.StringIO()), \
                        redirect_stderr(io.StringIO()) as err:
                    status = AdminCommandManager(env).execute_command(
                        'hotcopy', backup)
                self.assertEqual(PAYLOAD, stream.read())
        finally:
            env.shutdown()
        self.assertEqual(('', 0), (err.getvalue(), status))
        self.assertEqual(['read-me'],
                         [p.name for p in Path(backup).rglob('read-*')])
        env = Environment(backup)
        try:
            with Attachment(env, 'wiki', 'WikiStart', 'data.txt').open() as f:
                self.assertEqual(PAYLOAD, f.read())
        finally:
            env.shutdown()

    @unittest.skipIf(os.name == 'nt', 'directories are not synced on Windows')
    def test_file_system_which_cannot_sync_directories(self):
        fsync = os.fsync
        code = None

        def failing_fsync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(code, os.strerror(code))
            fsync(fd)

        with patch('os.fsync', failing_fsync):
            for code in (errno.EINVAL, errno.ENOTSUP):
                with self.subTest(code=code):
                    a = self._insert()
                    self.assertIsNotNone(a._stored)
                    a._replace(self._fetch(), io.BytesIO(PAYLOAD + b'new'),
                               len(PAYLOAD) + 3)
                    self._assert_payload(self._fetch(), PAYLOAD + b'new')
                    self._fetch().delete()
                    self.assertEqual([], os.listdir(storage_dir(self.env)))
            # The disk is failing. That's not a missing feature.
            code = errno.EIO
            with self.assertRaises(OSError) as caught:
                self._insert()
            self.assertEqual(errno.EIO, caught.exception.errno)
        self.assertEqual([], list(Attachment.select(self.env, 'wiki',
                                                    'Source')))

    @unittest.skipIf(os.name == 'nt', 'needs flock')
    def test_reason_of_failed_maintenance_lock(self):
        a = self._insert()
        for code, message in ((errno.EAGAIN, 'migration is running'),
                              (errno.ENOLCK, 'Cannot lock .*: ' +
                                             os.strerror(errno.ENOLCK))):
            with self.subTest(code=code), \
                    patch('fcntl.flock',
                          side_effect=OSError(code, os.strerror(code))), \
                    redirect_stdout(io.StringIO()):
                for command in (lambda: convert(self.env, True, ('--apply',)),
                                lambda: recover(self.env, ('--apply',))):
                    with self.assertRaisesRegex(AdminCommandError, message):
                        command()
        self.assertEqual(a._stored, self._fetch()._stored)

    @unittest.skipIf(os.name == 'nt', 'directories are not synced on Windows')
    def test_migration_without_directory_fsync(self):
        self._disable()
        attachment = self._insert()
        original = attachment.legacy_path
        self._enable()
        fsync = os.fsync

        def unsupported(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))
            fsync(fd)

        with patch('os.fsync', unsupported):
            self._command('compress', '--apply')
            compressed = self._fetch()
            self.assertIsNotNone(compressed._stored)
            self.assertFalse(os.path.exists(original))
            self._assert_payload(compressed)
            self._command('decompress', '--apply')
            restored = self._fetch()
            self.assertIsNone(restored._stored)
            self._assert_payload(restored)

        self.assertEqual(PAYLOAD, Path(original).read_bytes())
        self.assertEqual([], pending_journals(self.env))
        self.assertFalse(os.path.exists(compressed.path))

    def test_open_after_concurrent_replacement(self):
        # A list of attachments, e.g. of a ZIP download, still refers to the
        # representations which another process has replaced since.
        random_bytes = random.Random(3).randbytes(30000)
        for before, after in ((PAYLOAD, PAYLOAD + b'new'),
                              (PAYLOAD, random_bytes),
                              (random_bytes, PAYLOAD)):
            with self.subTest(before=before[:8], after=after[:8]):
                self._insert(content=before)
                listed, = Attachment.select(self.env, 'wiki', 'Source')
                self._fetch()._replace(self._fetch(), io.BytesIO(after),
                                       len(after))
                with listed.open() as f:
                    self.assertEqual(after, f.read())
                self.assertEqual(len(after), listed.size)
                # The object must not become a means to delete the newer one.
                with self.assertRaisesRegex(TracError, 'changed'):
                    listed.delete()
                self._assert_payload(self._fetch(), after)
                self._fetch().delete()
                with self.assertRaises(ResourceNotFound):
                    listed.open()

    def test_zip_while_attachment_is_replaced(self):
        for name in ('a.txt', 'b.txt'):
            self._insert(name)
        changed = PAYLOAD + b'new'
        opened = Attachment.open

        def replace_next(attachment):
            if attachment.filename == 'a.txt':
                b = self._fetch('b.txt')
                b._replace(self._fetch('b.txt'), io.BytesIO(changed),
                           len(changed))
            return opened(attachment)

        req = self._req('/zip-attachment/wiki/Source/')
        module = AttachmentModule(self.env)
        self.assertTrue(module.match_request(req))
        with patch.object(Attachment, 'open', replace_next), \
                self.assertRaises(RequestDone):
            module.process_request(req)
        with zipfile.ZipFile(io.BytesIO(req.response_sent.getvalue())) as z:
            self.assertEqual({'a.txt': PAYLOAD, 'b.txt': changed},
                             {name: z.read(name) for name in z.namelist()})

    def test_zip_records_the_metadata_of_the_replacement_it_serves(self):
        for compress in (True, False):
            with self.subTest(compress=compress):
                if not compress:
                    self._disable()
                before = self._insert('a.txt')
                changed = self._fetch('a.txt')
                changed.description = 'replacement description'
                data = PAYLOAD + b'after'
                opened = Attachment.open

                def replace_then_open(attachment):
                    changed._replace(before, io.BytesIO(data), len(data))
                    return opened(attachment)

                req = self._req('/zip-attachment/wiki/Source/')
                module = AttachmentModule(self.env)
                self.assertTrue(module.match_request(req))
                with patch.object(Attachment, 'open', replace_then_open), \
                        self.assertRaises(RequestDone):
                    module.process_request(req)
                with zipfile.ZipFile(req.response_sent) as z:
                    self.assertEqual(data, z.read('a.txt'))
                    self.assertEqual(b'replacement description',
                                     z.getinfo('a.txt').comment)
                self._fetch('a.txt').delete()

    def test_zip_with_newly_compressed_entry_requires_all_entries(self):
        self._disable()
        self._insert('a.txt')
        self._insert('b.txt')
        self._enable()
        opened = Attachment.open
        module = AttachmentModule(self.env)

        # Missing legacy entry can be encountered before or after the
        # formerly plain entry that is now stored as zstd.
        for missing, kept in (('a.txt', 'b.txt'), ('b.txt', 'a.txt')):
            with self.subTest(missing=missing):
                def replace_then_open(attachment):
                    if attachment.filename == missing:
                        raise ResourceNotFound('missing')
                    current = self._fetch(kept)
                    current._replace(self._fetch(kept), io.BytesIO(PAYLOAD),
                                     len(PAYLOAD))
                    return opened(attachment)

                req = self._req('/zip-attachment/wiki/Source/')
                self.assertTrue(module.match_request(req))
                with patch.object(Attachment, 'open', replace_then_open), \
                        self.assertRaises(ResourceNotFound):
                    module.process_request(req)
                self.assertEqual([], req.status_sent)
                self.assertEqual(b'', req.response_sent.getvalue())
                self._disable()
                self._fetch(kept)._replace(self._fetch(kept),
                                           io.BytesIO(PAYLOAD), len(PAYLOAD))
                self._enable()

    def test_zip_checks_the_actual_total_after_concurrent_replacement(self):
        for plain in (False, True):
            with self.subTest(initially_plain=plain):
                if plain:
                    self._disable()
                else:
                    self._enable()
                before = self._insert('a.txt')
                self._insert('b.txt')
                self._enable()
                self.env.config.set('attachment', 'max_zip_size',
                                    str(2 * len(PAYLOAD)))
                data = PAYLOAD + b'after'
                opened = Attachment.open

                def replace_then_open(attachment):
                    if attachment.filename == 'a.txt':
                        self._fetch('a.txt')._replace(before, io.BytesIO(data),
                                                      len(data))
                    return opened(attachment)

                req = self._req('/zip-attachment/wiki/Source/')
                module = AttachmentModule(self.env)
                self.assertTrue(module.match_request(req))
                with patch.object(Attachment, 'open', replace_then_open), \
                        self.assertRaisesRegex(TracError, 'Maximum total'):
                    module.process_request(req)
                self.assertEqual([], req.status_sent)
                self.assertEqual(b'', req.response_sent.getvalue())
                for name in ('a.txt', 'b.txt'):
                    self._fetch(name).delete()

    def test_changed_content_wins_over_matching_http_date(self):
        before = self._insert()
        # A browser sends both validators. The date only has second
        # precision, unlike the revision used by the ETag.
        stamp = int(os.stat(before.path).st_mtime)
        old = self._download()
        data = PAYLOAD + b'after'
        changed = self._fetch()
        changed._replace(before, io.BytesIO(data), len(data))
        os.utime(changed.path, (stamp, stamp))
        req = self._download(headers={
            'If-None-Match': old.headers_sent['ETag'],
            'If-Modified-Since': old.headers_sent['Last-Modified']})
        self.assertEqual('200', req.status_sent[0][:3])
        self.assertEqual(data, req.response_sent.getvalue())
        self.assertNotEqual(old.headers_sent['ETag'], req.headers_sent['ETag'])

    def test_matching_etag_does_not_open_the_compressed_payload(self):
        self._insert()
        fetched = self._download(authname='anonymous')
        with patch.object(Attachment, 'open',
                          side_effect=AssertionError('unexpected read')):
            cached = self._download(
                headers={'If-None-Match': fetched.headers_sent['ETag']},
                authname='anonymous')
        self.assertTrue(cached.status_sent[0].startswith('304'))
        self.assertEqual(b'', cached.response_sent.getvalue())

    def test_raw_uses_the_etag_of_the_opened_replacement(self):
        for compress in (True, False):
            with self.subTest(compress=compress):
                if not compress:
                    self._disable()
                before = self._insert()
                old = self._download('HEAD', authname='anonymous')
                data = PAYLOAD + b'after'
                opened = Attachment.open

                def replace_then_open(attachment):
                    self._fetch()._replace(before, io.BytesIO(data), len(data))
                    return opened(attachment)

                with patch.object(Attachment, 'open', replace_then_open):
                    raced = self._download(authname='anonymous')
                latest = self._download('HEAD', authname='anonymous')
                if raced._response is None:
                    result = raced.response_sent.getvalue()
                else:
                    with closing(raced._response) as response:
                        result = b''.join(response)
                self.assertEqual(data, result)
                self.assertNotEqual(old.headers_sent['ETag'],
                                    raced.headers_sent['ETag'])
                self.assertEqual(latest.headers_sent['ETag'],
                                 raced.headers_sent['ETag'])
                self._fetch().delete()

    def test_upload_without_access_to_private_storage(self):
        # E.g. trac-admin has created the directory as another user. Don't
        # silently store the attachment uncompressed.
        from trac import attachment_storage
        temporary_directory = attachment_storage.TemporaryDirectory

        def deny(dir, **kwargs):
            if os.path.basename(dir) == '.zstd-storage':
                raise builtins.PermissionError(errno.EACCES, 'denied', dir)
            return temporary_directory(dir=dir, **kwargs)

        self._insert()
        changed = PAYLOAD + b'new'
        with patch.object(attachment_storage, 'TemporaryDirectory', deny):
            with self.assertRaisesRegex(TracError, 'no access') as cm:
                self._insert('new.txt')
            self.assertNotIn(self.env.path, str(cm.exception))
            with self.assertRaisesRegex(TracError, 'no access'):
                self._fetch()._replace(self._fetch(), io.BytesIO(changed),
                                       len(changed))
        self._assert_payload(self._fetch())
        with self.assertRaises(ResourceNotFound):
            self._fetch('new.txt')
        self.assertEqual([], [name for _, _, files in
                              os.walk(self.env.attachments_dir)
                              for name in files if not name.endswith('.zst')])

    def test_failed_cleanup_does_not_fail_committed_upload(self):
        unlink, rmdir = os.unlink, os.rmdir
        failed = set()

        def fail(function):
            def remove(path, *args, **kwargs):
                if os.path.basename(path).startswith(UPLOAD_PREFIX) and \
                        os.path.lexists(path):
                    failed.add(function.__name__)
                    raise builtins.PermissionError(errno.EACCES, 'in use')
                return function(path, *args, **kwargs)
            return remove

        changed = PAYLOAD + b'new'
        with patch('os.unlink', fail(unlink)), patch('os.rmdir', fail(rmdir)):
            self._insert()
            self._assert_payload(self._fetch())
            self._fetch()._replace(self._fetch(), io.BytesIO(changed),
                                   len(changed))
        self.assertEqual({'unlink', 'rmdir'}, failed)
        self._assert_payload(self._fetch(), changed)
        self.assertEqual([], pending_journals(self.env))
        self.assertIn('Unpublished upload staging',
                      self._command('recover', '--dry-run'))


def test_suite():
    return makeSuite(AttachmentStorageTestCase)
