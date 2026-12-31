# -*- coding: utf-8 -*-
#
# Copyright (C) 2005-2026 Edgewall Software
# Copyright (c) 2026 update it, Inc.
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.
#
# This software consists of voluntary contributions made by many
# individuals. For the exact contribution history, see the revision
# history and logs, available at https://trac.edgewall.org/log/.

import io
import json
import os
import tempfile
import unittest
import unittest.mock
import zipfile
from datetime import datetime
from xml.dom import minidom

from trac.admin.api import console_datetime_format
from trac.admin.console import TracAdmin
from trac.admin.test import TracAdminTestCaseBase
from trac.attachment import Attachment, AttachmentModule, \
                            IAttachmentChangeListener, LegacyAttachmentPolicy
from trac.core import Component, ComponentMeta, implements, TracError
from trac.db.api import TransactionContextManager
from trac.db.pool import PooledConnection
from trac.db.util import IterableCursor
from trac.mimeview.api import Mimeview
from trac.perm import IPermissionPolicy, PermissionCache, PermissionError
from trac.resource import (IResourceManager, Resource, ResourceNotFound,
                           resource_exists)
from trac.test import EnvironmentStub, Mock, MockRequest, makeSuite, mkdtemp
from trac.util.datefmt import format_datetime, to_utimestamp, utc
from trac.web.api import HTTPBadRequest, RequestDone
from trac.web.chrome import Chrome
from trac.wiki.model import WikiPage


hashes = {
    '42': '92cfceb39d57d914ed8b14d0e37643de0797ae56',
    'Foo.Mp3': '95797b6eb253337ff2c54e0881e2b747ec394f51',
    'SomePage': 'd7e80bae461ca8568e794792f5520b603f540e06',
    'Teh bar.jpg': 'ed9102c4aa099e92baf1073f824d21c5e4be5944',
    'Teh foo.txt': 'ab97ba98d98fcf72b92e33a66b07077010171f70',
    'bar.7z': '6c9600ad4d59ac864e6f0d2030c1fc76b4b406cb',
    'bar.jpg': 'ae0faa593abf2b6f8871f6f32fe5b28d1c6572be',
    'foo.$$$': 'eefc6aa745dbe129e8067a4a57637883edd83a8a',
    'foo.2.txt': 'a8fcfcc2ef4e400ee09ae53c1aabd7f5a5fda0c7',
    'foo.txt': '9206ac42b532ef8e983470c251f4e1a365fd636c',
    'bar.aäc': '70d0e3b813fdc756602d82748719a3ceb85cbf29',
    'ÜberSicht': 'a16c6837f6d3d2cc3addd68976db1c55deb694c8',
}


class TicketOnlyViewsTicket(Component):
    implements(IPermissionPolicy)

    def check_permission(self, action, username, resource, perm):
        if action.startswith('TICKET_'):
            return resource.realm == 'ticket'
        else:
            return None


class ResourceManagerStub(Component):
    """Fake implementation of IResourceManager."""

    implements(IResourceManager)

    def get_resource_realms(self):
        yield 'parent_realm'

    def get_resource_url(self, resource, href, **kwargs):
        return href(resource.realm, resource.id, version=resource.version)

    def get_resource_description(self, resource, format='default',
                                 context=None, **kwargs):
        pass

    def resource_exists(self, resource):
        return resource.id == 'parent_id'


class AttachmentTestCase(unittest.TestCase):

    attachment_change_listeners = []

    @classmethod
    def setUpClass(cls):
        class AttachmentChangeListener(Component):
            implements(IAttachmentChangeListener)

            def __init__(self):
                self.added_call_count = 0
                self.deleted_call_count = 0
                self.moved_call_count = 0
                self.reparented_call_count = 0
                self.moved_old_parent_realm = None
                self.moved_old_parent_id = None
                self.moved_old_filename = None
                self.reparented_old_parent_realm = None
                self.reparented_old_parent_id = None

            def attachment_added(self, attachment):
                self.added_call_count += 1

            def attachment_deleted(self, attachment):
                self.deleted_call_count += 1

            def attachment_moved(self, attachment, old_parent_realm,
                                 old_parent_id, old_filename):
                self.moved_call_count += 1
                self.moved_old_parent_realm = old_parent_realm
                self.moved_old_parent_id = old_parent_id
                self.moved_old_filename = old_filename

        class LegacyChangeListener(Component):
            implements(IAttachmentChangeListener)

            def __init__(self):
                self.added_called = 0
                self.deleted_called = 0

            def attachment_added(self, attachment):
                self.added_called += 1

            def attachment_deleted(self, attachment):
                self.deleted_called += 1

        cls.attachment_change_listeners = [AttachmentChangeListener,
                                           LegacyChangeListener]

    @classmethod
    def tearDownClass(cls):
        for listener in cls.attachment_change_listeners:
            ComponentMeta.deregister(listener)

    def setUp(self):
        self.env = EnvironmentStub(enable=('trac.*', TicketOnlyViewsTicket))
        self.env.path = mkdtemp()
        self.env.config.set('trac', 'permission_policies',
                            'TicketOnlyViewsTicket, LegacyAttachmentPolicy')
        self.env.config.set('attachment', 'max_size', 512)

        self.perm = PermissionCache(self.env)
        self.datetime = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
        with self.env.db_transaction as db:
            db("INSERT INTO wiki (name,version) VALUES ('WikiStart',1)")
            db("INSERT INTO wiki (name,version) VALUES ('SomePage',1)")
            db("INSERT INTO ticket (id) VALUES (42)")
            db("INSERT INTO ticket (id) VALUES (43)")
            db("INSERT INTO attachment VALUES (%s,%s,%s,%s,%s,%s,%s)",
               ('ticket', '43', 'foo.txt', 8, to_utimestamp(self.datetime),
                'A comment', 'joe'))

    def tearDown(self):
        self.env.reset_db_and_disk()

    def _wiki_files(self):
        files = {'one.txt': b'first', 'two.txt': b'second'}
        for name, data in files.items():
            Attachment(self.env, 'wiki', 'SomePage').insert(
                name, io.BytesIO(data), len(data))
        return files

    def _assert_files(self, page, files):
        attachments = list(Attachment.select(self.env, 'wiki', page))
        self.assertEqual(set(files), {a.filename for a in attachments})
        for attachment in attachments:
            with attachment.open() as f:
                self.assertEqual(files[attachment.filename], f.read())

    def _target_path(self, name):
        return Attachment._get_path(self.env.attachments_dir, 'wiki',
                                    'Changed', name)

    def _interrupt_commit(self, committed):
        first = True

        def finish(connection):
            nonlocal first
            if first:
                first = False
                if committed:
                    connection.cnx.commit()
                raise OSError("simulated lost commit response")
            return connection.cnx.commit()

        return unittest.mock.patch.object(PooledConnection, 'commit',
                                          finish, create=True)

    def test_wiki_rename_failed_commit_restores_multiple_attachments(self):
        files = self._wiki_files()
        with self._interrupt_commit(False), self.assertRaises(OSError):
            WikiPage(self.env, 'SomePage').rename('Changed')
        self._assert_files('SomePage', files)
        for name in files:
            self.assertFalse(os.path.lexists(self._target_path(name)))
        WikiPage(self.env, 'SomePage').rename('Changed')
        self._assert_files('Changed', files)

    def test_wiki_delete_failed_commit_restores_multiple_attachments(self):
        files = self._wiki_files()
        with self._interrupt_commit(False), self.assertRaises(OSError):
            WikiPage(self.env, 'SomePage').delete()
        self._assert_files('SomePage', files)
        WikiPage(self.env, 'SomePage').delete()
        self._assert_files('SomePage', {})

    def test_rename_late_file_failure_rolls_back_earlier_files(self):
        files = self._wiki_files()
        rename = os.rename
        calls = []

        def fail_second(src, dst):
            calls.append(src)
            if len(calls) == 2:
                raise OSError('injected disk error')
            return rename(src, dst)

        with unittest.mock.patch('trac.attachment.os.rename', fail_second), \
                self.assertRaises(TracError):
            WikiPage(self.env, 'SomePage').rename('Changed')
        self.assertEqual(2, len(calls))
        self._assert_files('SomePage', files)
        for name in files:
            self.assertFalse(os.path.lexists(self._target_path(name)))

    def test_delete_late_file_failure_rolls_back_earlier_files(self):
        files = self._wiki_files()
        rename = os.rename
        count = 0

        def fail_second(src, dst):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError('injected disk error')
            return rename(src, dst)

        with unittest.mock.patch('trac.attachment.os.rename', fail_second), \
                self.assertRaises(TracError):
            WikiPage(self.env, 'SomePage').delete()
        self.assertEqual(2, count)
        self._assert_files('SomePage', files)

    def test_rollback_without_hard_links(self):
        files = self._wiki_files()
        with unittest.mock.patch('trac.attachment.os.link',
                                 side_effect=OSError('unsupported')):
            with self.assertRaises(ValueError):
                with self.env.db_transaction:
                    WikiPage(self.env, 'SomePage').rename('Changed')
                    raise ValueError('outer transaction failed')
        self._assert_files('SomePage', files)
        for name in files:
            self.assertFalse(os.path.lexists(self._target_path(name)))

    def test_explicit_rollback_keeps_source_files(self):
        files = self._wiki_files()
        with self.env.db_transaction as db:
            WikiPage(self.env, 'SomePage').delete()
            db.rollback()
        self._assert_files('SomePage', files)

    def test_later_exception_does_not_undo_an_explicit_commit(self):
        files = self._wiki_files()
        with self.assertRaises(ValueError):
            with self.env.db_transaction as db:
                WikiPage(self.env, 'SomePage').rename('Changed')
                db.commit()
                raise ValueError('later operation failed')
        self._assert_files('Changed', files)
        self._assert_files('SomePage', {})

    def test_caught_staging_failure_cannot_commit_record_change(self):
        files = self._wiki_files()
        with self.assertRaisesRegex(TracError, 'Cannot commit'):
            with self.env.db_transaction:
                with unittest.mock.patch('trac.attachment.os.rename',
                                         side_effect=OSError('disk error')):
                    with self.assertRaises(TracError):
                        WikiPage(self.env, 'SomePage').delete()
        self._assert_files('SomePage', files)

    def test_lost_commit_response_keeps_recovery_and_committed_files(self):
        files = self._wiki_files()
        with self._interrupt_commit(True), self.assertRaises(OSError):
            WikiPage(self.env, 'SomePage').rename('Changed')
        self._assert_files('Changed', files)
        self._assert_files('SomePage', {})
        self.assertEqual(files, self._saved_rename_files())

    def _saved_rename_files(self):
        saved = {}
        for root, dirs, names in os.walk(self.env.attachments_dir):
            if 'metadata.json' in names:
                with open(os.path.join(root, 'metadata.json'),
                          encoding='utf-8') as f:
                    metadata = json.load(f)
                key = metadata['source']
                self.assertEqual(['wiki', 'SomePage'], key[:2])
                self.assertEqual(['wiki', 'Changed', key[2]],
                                 metadata['target'])
                with open(os.path.join(root, 'original'), 'rb') as f:
                    saved[key[2]] = f.read()
        return saved

    def test_explicit_rollback_restores_remaining_attachments(self):
        files = self._wiki_files()
        source = Attachment(self.env, 'wiki', 'SomePage', 'two.txt').path
        with self.env.db_transaction as db:
            WikiPage(self.env, 'SomePage').rename('Changed')
            # A file created at the old name must never be overwritten.
            os.makedirs(os.path.dirname(source))
            with open(source, 'xb') as f:
                f.write(b'new file')
            with self.assertRaisesRegex(TracError, 'recovery is incomplete'):
                db.rollback()
            self.assertTrue(WikiPage(self.env, 'SomePage').exists)
            self.assertFalse(WikiPage(self.env, 'Changed').exists)
            self._assert_files('SomePage', {**files, 'two.txt': b'new file'})
        self.assertFalse(os.path.lexists(self._target_path('one.txt')))
        with open(self._target_path('two.txt'), 'rb') as f:
            self.assertEqual(files['two.txt'], f.read())
        self.assertEqual({'two.txt': files['two.txt']},
                         self._saved_rename_files())

    @unittest.skipUnless(os.name == 'posix' and os.geteuid() != 0,
                         'requires unprivileged POSIX directory permissions')
    def test_explicit_rollback_permission_denied_preserves_every_original(self):
        files = self._wiki_files()
        source = Attachment(self.env, 'wiki', 'SomePage', 'one.txt').path
        directory = os.path.dirname(source)
        with self.env.db_transaction as db:
            WikiPage(self.env, 'SomePage').rename('Changed')
            os.makedirs(directory, mode=0o500)
            try:
                with self.assertRaisesRegex(TracError,
                                            'recovery is incomplete') as cm:
                    db.rollback()
            finally:
                os.chmod(directory, 0o700)
            self.assertEqual(2, len(cm.exception.__cause__.exceptions))
            self.assertTrue(WikiPage(self.env, 'SomePage').exists)
            self.assertFalse(WikiPage(self.env, 'Changed').exists)
            for name, data in files.items():
                attachment = Attachment(self.env, 'wiki', 'SomePage', name)
                with self.assertRaises(ResourceNotFound):
                    attachment.open()
                with open(self._target_path(name), 'rb') as f:
                    self.assertEqual(data, f.read())
        self.assertEqual(files, self._saved_rename_files())

    def test_rollback_does_not_remove_changed_destination(self):
        files = self._wiki_files()
        dest = self._target_path('two.txt')
        with self.env.db_transaction as db:
            WikiPage(self.env, 'SomePage').rename('Changed')
            # Even an in-place update of equal length and preserved mtime
            # must neither alter the recovery original nor be unlinked.
            st = os.stat(dest)
            with open(dest, 'wb') as f:
                f.write(b'modify')
            os.utime(dest, ns=(st.st_atime_ns, st.st_mtime_ns))
            with self.assertRaisesRegex(TracError, 'recovery is incomplete'):
                db.rollback()
        self._assert_files('SomePage', files)
        self.assertFalse(os.path.lexists(self._target_path('one.txt')))
        with open(dest, 'rb') as f:
            self.assertEqual(b'modify', f.read())
        source = Attachment(self.env, 'wiki', 'SomePage', 'two.txt').path
        with open(source, 'wb') as f:
            f.write(b'new source after rollback')
        self.assertEqual({'two.txt': files['two.txt']},
                         self._saved_rename_files())

    def test_implicit_rollback_preserves_operation_error_and_cause(self):
        files = self._wiki_files()
        source = Attachment(self.env, 'wiki', 'SomePage', 'two.txt').path
        original = ValueError('operation failed')
        cause = KeyError('original cause')
        with self.assertRaises(ValueError) as cm:
            with self.env.db_transaction:
                WikiPage(self.env, 'SomePage').rename('Changed')
                os.makedirs(os.path.dirname(source))
                with open(source, 'xb') as f:
                    f.write(b'new file')
                raise original from cause
        self.assertIs(original, cm.exception)
        self.assertIs(cause, cm.exception.__cause__)
        self.assertTrue(any('recovery is incomplete' in note
                            for note in getattr(cm.exception, '__notes__', ())))
        self.assertTrue(WikiPage(self.env, 'SomePage').exists)
        self.assertFalse(WikiPage(self.env, 'Changed').exists)
        self.assertEqual({'two.txt': files['two.txt']},
                         self._saved_rename_files())

    def test_cleanup_failure_does_not_undo_committed_rename(self):
        files = self._wiki_files()
        with unittest.mock.patch('trac.attachment.shutil.rmtree',
                                 side_effect=OSError('cleanup failed')):
            WikiPage(self.env, 'SomePage').rename('Changed')
        self._assert_files('Changed', files)
        self._assert_files('SomePage', {})
        self.assertEqual(files, self._saved_rename_files())

    def test_new_attachment(self):
        attachment = Attachment(self.env, 'ticket', 42)
        self.assertIsNone(attachment.filename)
        self.assertIsNone(attachment.description)
        self.assertIsNone(attachment.size)
        self.assertIsNone(attachment.date)
        self.assertIsNone(attachment.author)
        self.assertEqual('<Attachment None>', repr(attachment))

    def test_existing_attachment(self):
        attachment = Attachment(self.env, 'ticket', 43, 'foo.txt')
        self.assertEqual('foo.txt', attachment.filename)
        self.assertEqual('A comment', attachment.description)
        self.assertEqual(8, attachment.size)
        self.assertEqual(self.datetime, attachment.date)
        self.assertEqual('joe', attachment.author)
        self.assertEqual("<Attachment 'foo.txt'>", repr(attachment))

    def test_existing_attachment_from_resource(self):
        resource = Resource('ticket', 43).child('attachment', 'foo.txt')
        attachment = Attachment(self.env, resource)
        self.assertEqual('foo.txt', attachment.filename)
        self.assertEqual('A comment', attachment.description)
        self.assertEqual(8, attachment.size)
        self.assertEqual(self.datetime, attachment.date)
        self.assertEqual('joe', attachment.author)
        self.assertEqual("<Attachment 'foo.txt'>", repr(attachment))

    def test_get_path(self):
        attachment = Attachment(self.env, 'ticket', 42)
        attachment.filename = 'foo.txt'
        self.assertEqual(os.path.join(self.env.attachments_dir, 'ticket',
                                      hashes['42'][0:3], hashes['42'],
                                      hashes['foo.txt'] + '.txt'),
                         attachment.path)
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.filename = 'bar.jpg'
        self.assertEqual(os.path.join(self.env.attachments_dir, 'wiki',
                                      hashes['SomePage'][0:3],
                                      hashes['SomePage'],
                                      hashes['bar.jpg'] + '.jpg'),
                         attachment.path)

    def test_path_extension(self):
        attachment = Attachment(self.env, 'ticket', 42)
        attachment.filename = 'Foo.Mp3'
        self.assertEqual(os.path.join(self.env.attachments_dir, 'ticket',
                                      hashes['42'][0:3], hashes['42'],
                                      hashes['Foo.Mp3'] + '.Mp3'),
                         attachment.path)
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.filename = 'bar.7z'
        self.assertEqual(os.path.join(self.env.attachments_dir, 'wiki',
                                      hashes['SomePage'][0:3],
                                      hashes['SomePage'],
                                      hashes['bar.7z'] + '.7z'),
                         attachment.path)
        attachment = Attachment(self.env, 'ticket', 42)
        attachment.filename = 'foo.$$$'
        self.assertEqual(os.path.join(self.env.attachments_dir, 'ticket',
                                      hashes['42'][0:3], hashes['42'],
                                      hashes['foo.$$$']),
                         attachment.path)
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.filename = 'bar.aäc'
        self.assertEqual(os.path.join(self.env.attachments_dir, 'wiki',
                                      hashes['SomePage'][0:3],
                                      hashes['SomePage'],
                                      hashes['bar.aäc']),
                         attachment.path)

    def test_get_path_encoded(self):
        attachment = Attachment(self.env, 'ticket', 42)
        attachment.filename = 'Teh foo.txt'
        self.assertEqual(os.path.join(self.env.attachments_dir, 'ticket',
                                      hashes['42'][0:3], hashes['42'],
                                      hashes['Teh foo.txt'] + '.txt'),
                         attachment.path)
        attachment = Attachment(self.env, 'wiki', 'ÜberSicht')
        attachment.filename = 'Teh bar.jpg'
        self.assertEqual(os.path.join(self.env.attachments_dir, 'wiki',
                                      hashes['ÜberSicht'][0:3],
                                      hashes['ÜberSicht'],
                                      hashes['Teh bar.jpg'] + '.jpg'),
                         attachment.path)

    def test_select_empty(self):
        with self.assertRaises(StopIteration):
            next(Attachment.select(self.env, 'ticket', 42))
        with self.assertRaises(StopIteration):
            next(Attachment.select(self.env, 'wiki', 'SomePage'))

    def test_insert(self):
        attachment = Attachment(self.env, 'ticket', 42)
        attachment.insert('foo.txt', io.BytesIO(), 0, 1)
        attachment = Attachment(self.env, 'ticket', 42)
        attachment.insert('bar.jpg', io.BytesIO(), 0, 2)

        attachments = Attachment.select(self.env, 'ticket', 42)
        self.assertEqual('foo.txt', next(attachments).filename)
        self.assertEqual('bar.jpg', next(attachments).filename)
        with self.assertRaises(StopIteration):
            next(attachments)

    def test_insert_rolls_back_when_closing_output_fails(self):
        class FailedClose(io.BufferedWriter):
            def close(self):
                if not self.closed:
                    super().close()
                    raise OSError('late write error')

        attachment = Attachment(self.env, 'ticket', 42)
        create_file = attachment._create_unique_file

        def create(*args, **kwargs):
            name, stream = create_file(*args, **kwargs)
            return name, FailedClose(stream.detach())

        with unittest.mock.patch.object(attachment, '_create_unique_file',
                                        create), \
                unittest.mock.patch.object(attachment, 'notify_added') as notify:
            with self.assertRaisesRegex(OSError, 'late write error'):
                attachment.insert('foo.txt', io.BytesIO(b'old'), 3)
            notify.assert_not_called()

        self.assertIsNone(attachment.filename)
        self.assertEqual([], os.listdir(attachment.path))
        self.assertEqual([], list(Attachment.select(self.env, 'ticket', 42)))
        attachment.insert('foo.txt', io.BytesIO(b'retry'), 5)
        self.assertEqual('foo.txt', attachment.filename)
        with attachment.open() as stream:
            self.assertEqual(b'retry', stream.read())

    def test_insert_failed_commit_removes_file_and_can_be_retried(self):
        attachment = Attachment(self.env, 'ticket', 42)
        with self._interrupt_commit(False), self.assertRaises(OSError):
            attachment.insert('foo.txt', io.BytesIO(b'first'), 5)
        self.assertIsNone(attachment.filename)
        self.assertEqual([], os.listdir(attachment.path))
        self.assertEqual([], list(Attachment.select(self.env, 'ticket', 42)))
        attachment.insert('foo.txt', io.BytesIO(b'retry'), 5)
        self.assertEqual('foo.txt', attachment.filename)
        with attachment.open() as stream:
            self.assertEqual(b'retry', stream.read())

    def test_insert_lost_commit_response_keeps_stored_attachment(self):
        attachment = Attachment(self.env, 'ticket', 42)
        with self._interrupt_commit(True), \
                unittest.mock.patch.object(attachment,
                                           'notify_added') as notify:
            with self.assertRaises(OSError):
                attachment.insert('foo.txt', io.BytesIO(b'saved'), 5)
            notify.assert_not_called()
        saved, = Attachment.select(self.env, 'ticket', 42)
        self.assertEqual('foo.txt', saved.filename)
        with saved.open() as stream:
            self.assertEqual(b'saved', stream.read())

    def test_insert_lost_commit_response_keeps_later_attachment(self):
        # The attachment is stored, but the response to the commit is lost.
        # Before the cleanup, another request deletes it, and a third one
        # creates the same name, either before the keys are reserved or
        # (having only created its file yet) while they are.
        end_transaction = Attachment._end_failed_transaction
        discard_file = Attachment.discard_file

        def delete():
            Attachment(self.env, 'ticket', 42, 'foo.txt').delete()

        def insert():
            later = Attachment(self.env, 'ticket', 42)
            later.insert('foo.txt', io.BytesIO(b'later upload'), 12)

        def stored_before(transaction):
            end_transaction(transaction)
            delete()
            insert()

        def deleted_before(transaction):
            end_transaction(transaction)
            delete()

        def created_meanwhile(attachment):
            with open(attachment.path, 'xb') as f:
                f.write(b'later upload')
            discard_file(attachment)

        with self.subTest('stored'):
            attachment = Attachment(self.env, 'ticket', 42)
            with self._interrupt_commit(True), \
                    unittest.mock.patch.object(
                        Attachment, '_end_failed_transaction',
                        staticmethod(stored_before)), \
                    self.assertRaises(OSError):
                attachment.insert('foo.txt', io.BytesIO(b'first'), 5)
            with Attachment(self.env, 'ticket', 42, 'foo.txt').open() as f:
                self.assertEqual(b'later upload', f.read())
            delete()
        with self.subTest('created'):
            attachment = Attachment(self.env, 'ticket', 42)
            with self._interrupt_commit(True), \
                    unittest.mock.patch.object(
                        Attachment, '_end_failed_transaction',
                        staticmethod(deleted_before)), \
                    unittest.mock.patch.object(Attachment, 'discard_file',
                                               created_meanwhile), \
                    self.assertRaises(OSError):
                attachment.insert('foo.txt', io.BytesIO(b'first'), 5)
            name, = os.listdir(attachment.path)
            with open(os.path.join(attachment.path, name), 'rb') as f:
                self.assertEqual(b'later upload', f.read())

    def test_insert_keeps_file_if_rollback_cannot_be_confirmed(self):
        attachment = Attachment(self.env, 'ticket', 42)

        @staticmethod
        def unconfirmed(env, transaction, attachments):
            Attachment._end_failed_transaction(transaction)
            return False

        with self._interrupt_commit(False), \
                unittest.mock.patch.object(Attachment, 'discard_uncommitted',
                                           unconfirmed):
            with self.assertRaises(OSError):
                attachment.insert('foo.txt', io.BytesIO(b'kept'), 4)
        name, = os.listdir(attachment.path)
        with open(os.path.join(attachment.path, name), 'rb') as stream:
            self.assertEqual(b'kept', stream.read())

    def test_insert_exact_filename_collision_preserves_existing_file(self):
        first = Attachment(self.env, 'ticket', 42)
        first.insert('foo.txt', io.BytesIO(b'original'), 8)
        other = Attachment(self.env, 'ticket', 42)
        with self.assertRaises(TracError):
            other.insert('foo.txt', io.BytesIO(b'other'), 5,
                         exact_filename=True)
        self.assertIsNone(other.filename)
        with first.open() as stream:
            self.assertEqual(b'original', stream.read())
        saved = list(Attachment.select(self.env, 'ticket', 42))
        self.assertEqual(['foo.txt'], [a.filename for a in saved])

    def test_insert_unique(self):
        attachment = Attachment(self.env, 'ticket', 42)
        attachment.insert('foo.txt', io.BytesIO(), 0)
        self.assertEqual('foo.txt', attachment.filename)
        attachment = Attachment(self.env, 'ticket', 42)
        attachment.insert('foo.txt', io.BytesIO(), 0)
        self.assertEqual('foo.2.txt', attachment.filename)
        self.assertEqual(os.path.join(self.env.attachments_dir, 'ticket',
                                      hashes['42'][0:3], hashes['42'],
                                      hashes['foo.2.txt'] + '.txt'),
                         attachment.path)
        self.assertTrue(os.path.exists(attachment.path))

    def test_insert_outside_attachments_dir(self):
        attachment = Attachment(self.env, '../../../../../sth/private', 42)
        with self.assertRaises(TracError):
            attachment.insert('foo.txt', io.BytesIO(), 0)

    def test_delete(self):
        attachment1 = Attachment(self.env, 'wiki', 'SomePage')
        attachment1.insert('foo.txt', io.BytesIO(), 0)
        attachment2 = Attachment(self.env, 'wiki', 'SomePage')
        attachment2.insert('bar.jpg', io.BytesIO(), 0)

        attachments = Attachment.select(self.env, 'wiki', 'SomePage')
        self.assertEqual(2, len(list(attachments)))

        attachment1.delete()
        attachment2.delete()

        self.assertFalse(os.path.exists(attachment1.path))
        self.assertFalse(os.path.exists(attachment2.path))

        attachments = Attachment.select(self.env, 'wiki', 'SomePage')
        self.assertEqual(0, len(list(attachments)))

    def test_delete_file_gone(self):
        """
        Verify that deleting an attachment works even if the referenced file
        doesn't exist for some reason.
        """
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)
        os.unlink(attachment.path)

        attachment.delete()

    def test_rename(self):
        """Rename an attachment."""
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)
        original_path = attachment.path
        self.assertTrue(os.path.exists(original_path))
        attachments = Attachment.select(self.env, 'wiki', 'SomePage')
        self.assertEqual(1, len(list(attachments)))

        attachment.move(new_filename='bar.txt')

        attachments = Attachment.select(self.env, 'wiki', 'SomePage')
        self.assertEqual(1, len(list(attachments)))
        self.assertEqual('wiki', attachment.parent_realm)
        self.assertEqual('SomePage', attachment.parent_id)
        self.assertEqual('bar.txt', attachment.filename)
        self.assertFalse(os.path.exists(original_path))
        self.assertTrue(os.path.exists(attachment.path))

    def test_move_nonexistent_attachment_raises(self):
        """TracError is raised when moving a non-existent attachment."""
        attachment = Attachment(self.env, 'wiki', 'SomePage')

        with self.assertRaises(TracError) as cm:
            attachment.move(attachment.parent_realm, attachment.parent_id,
                            attachment.filename)
        self.assertEqual("Cannot rename non-existent attachment",
                         str(cm.exception))

    def test_move_attachment_not_modified_raises(self):
        """TracError is raised when attachment not modified on move."""
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)

        with self.assertRaises(TracError) as cm:
            attachment.move(attachment.parent_realm, attachment.parent_id,
                            attachment.filename)
        self.assertEqual("Attachment not modified", str(cm.exception))

    def test_move_attachment_to_nonexistent_resource_raises(self):
        """TracError is raised moving an attachment to nonexistent resource
        """
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)

        with self.assertRaises(TracError) as cm:
            attachment.move('wiki', 'NonExistentPage')
        self.assertEqual("NonExistentPage doesn't exist, can't move attachment",
                         str(cm.exception))

    def test_move_attachment_to_existing_path_raises(self):
        """TracError is raised if target already exists"""
        attachment1 = Attachment(self.env, 'wiki', 'SomePage')
        attachment1.insert('foo.txt', io.BytesIO(), 0)
        attachment2 = Attachment(self.env, 'wiki', 'SomePage')
        attachment2.insert('bar.txt', io.BytesIO(), 0)

        with self.assertRaises(TracError) as cm:
            attachment1.move(new_filename=attachment2.filename)
        self.assertEqual('Cannot move attachment "foo.txt" to "wiki:SomePage: '
                         'bar.txt" as it already exists', str(cm.exception))

    def test_attachment_change_listeners_called(self):
        """The move method calls attachment change listeners"""
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)
        attachment.move(new_realm='ticket', new_id=42)
        attachment.delete()

        modern_listener = self.attachment_change_listeners[0](self.env)
        self.assertEqual(1, modern_listener.added_call_count)
        self.assertEqual(1, modern_listener.deleted_call_count)
        self.assertEqual(1, modern_listener.moved_call_count)
        self.assertEqual('wiki', modern_listener.moved_old_parent_realm)
        self.assertEqual('SomePage', modern_listener.moved_old_parent_id)
        self.assertEqual('foo.txt', modern_listener.moved_old_filename)
        legacy_listener = self.attachment_change_listeners[0](self.env)
        self.assertEqual(1, legacy_listener.added_call_count)
        self.assertEqual(1, legacy_listener.deleted_call_count)

    def test_attachment_reparented_not_called_on_rename(self):
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)
        attachment.move(new_filename='bar.txt')

        modern_listener = self.attachment_change_listeners[0](self.env)
        self.assertEqual(1, modern_listener.moved_call_count)
        self.assertEqual(0, modern_listener.reparented_call_count)

    def test_reparent(self):
        """Change the parent realm and parent id of an attachment
        """
        attachment1 = Attachment(self.env, 'wiki', 'SomePage')
        attachment1.insert('foo.txt', io.BytesIO(), 0)
        path1 = attachment1.path
        attachment2 = Attachment(self.env, 'wiki', 'SomePage')
        attachment2.insert('bar.jpg', io.BytesIO(), 0)

        attachments = Attachment.select(self.env, 'wiki', 'SomePage')
        self.assertEqual(2, len(list(attachments)))
        attachments = Attachment.select(self.env, 'ticket', 42)
        self.assertEqual(0, len(list(attachments)))
        self.assertTrue(os.path.exists(path1) and os.path.exists(attachment2.path))

        attachment1.move('ticket', 42)
        self.assertEqual('ticket', attachment1.parent_realm)
        self.assertEqual('ticket', attachment1.resource.parent.realm)
        self.assertEqual('42', attachment1.parent_id)
        self.assertEqual('42', attachment1.resource.parent.id)

        attachments = Attachment.select(self.env, 'wiki', 'SomePage')
        self.assertEqual(1, len(list(attachments)))
        attachments = Attachment.select(self.env, 'ticket', 42)
        self.assertEqual(1, len(list(attachments)))
        self.assertFalse(os.path.exists(path1) and os.path.exists(attachment1.path))
        self.assertTrue(os.path.exists(attachment2.path))

    def test_reparent_all_to_unknown_realm(self):
        """TracError is raised when reparenting an attachment unknown realm
        """
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('bar.txt', io.BytesIO(), 0)

        with self.assertRaises(TracError) as cm:
            Attachment.reparent_all(self.env, 'wiki', 'SomePage',
                                    'unknown_realm', 'UnknownId')
        self.assertEqual("unknown_realm doesn't exist, can't move attachment",
                         str(cm.exception))

    def test_reparent_all(self):
        """Change the parent realm and parent id of multiple attachments.
        """
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('bar.txt', io.BytesIO(), 0)
        attachments = Attachment.select(self.env, 'wiki', 'SomePage')
        self.assertEqual(2, len(list(attachments)))
        attachments = Attachment.select(self.env, 'wiki', 'WikiStart')
        self.assertEqual(0, len(list(attachments)))

        Attachment.reparent_all(self.env, 'wiki', 'SomePage',
                                'wiki', 'WikiStart')

        attachments = Attachment.select(self.env, 'wiki', 'SomePage')
        self.assertEqual(0, len(list(attachments)))
        attachments = Attachment.select(self.env, 'wiki', 'WikiStart')
        self.assertEqual(2, len(list(attachments)))

    def test_legacy_permission_on_parent(self):
        """Ensure that legacy action tests are done on parent.  As
        `ATTACHMENT_VIEW` maps to `TICKET_VIEW`, the `TICKET_VIEW` is tested
        against the ticket's resource."""
        attachment = Attachment(self.env, 'ticket', 42)
        self.assertIn('ATTACHMENT_VIEW', self.perm(attachment.resource))

    def test_resource_exists(self):
        att = Attachment(self.env, 'wiki', 'WikiStart')
        att.insert('file.txt', io.BytesIO(b'x'), 1)
        self.assertTrue(resource_exists(self.env, att.resource))


class AttachmentModuleTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(enable=('trac.*', ResourceManagerStub,))
        self.env.path = mkdtemp()

    def tearDown(self):
        self.env.reset_db_and_disk()

    def test_view_text_encoding_and_cache_variant(self):
        raw = '日本語の添付ファイル'.encode('cp932')
        path = '/attachment/parent_realm/parent_id/notes.txt'
        attachment = Attachment(self.env, 'parent_realm', 'parent_id')
        attachment.insert('notes.txt', io.BytesIO(raw), len(raw))
        module = AttachmentModule(self.env)
        auto = MockRequest(self.env, path_info=path)
        self.assertTrue(module.match_request(auto))
        template, data = module.process_request(auto)[:2]
        self.assertEqual('attachment.html', template)
        preview = data['preview']
        self.assertEqual('Windows-31J (CP932)', preview['encoding'])
        self.assertIn('日本語の添付ファイル', str(preview['rendered']))
        auto.send_response(200)
        auto.end_headers()
        etag = auto.headers_sent['ETag']

        manual = MockRequest(self.env, path_info=path,
                             args={'encoding': 'utf-8'})
        manual.environ['HTTP_IF_NONE_MATCH'] = etag
        self.assertTrue(module.match_request(manual))
        preview = module.process_request(manual)[1]['preview']
        self.assertEqual('UTF-8', preview['encoding'])
        self.assertEqual('replacement', preview['encoding_source'])
        manual.send_response(200)
        manual.end_headers()
        self.assertNotEqual(etag, manual.headers_sent['ETag'])

    def test_invalid_post_request_raises_exception(self):

        path_info = '/attachment/parent_realm/parent_id/attachment_id'
        attachment = Attachment(self.env, 'parent_realm', 'parent_id')
        attachment.insert('attachment_id', io.BytesIO(), 0, 1)
        req = MockRequest(self.env, method='POST', action=None,
                          path_info=path_info)
        module = AttachmentModule(self.env)

        self.assertTrue(module.match_request(req))
        with self.assertRaises(HTTPBadRequest):
            module.process_request(req)

    def test_post_request_without_attachment_raises_exception(self):
        """TracError is raised for POST request with no file."""
        path_info = '/attachment/parent_realm/parent_id'
        req = MockRequest(self.env, path_info=path_info, method='POST',
                          args={'action': 'new'})
        module = AttachmentModule(self.env)

        self.assertTrue(module.match_request(req))
        with self.assertRaises(TracError) as cm:
            module.process_request(req)
        self.assertEqual("No file uploaded", str(cm.exception))

    def test_post_request_with_empty_attachment_raises_exception(self):
        """TracError is raised for POST request with empty file."""
        module = AttachmentModule(self.env)
        path_info = '/attachment/parent_realm/parent_id'
        with tempfile.NamedTemporaryFile('rb', dir=self.env.path) as file_:
            upload = Mock(filename=file_.name, file=file_)
            req = MockRequest(self.env, path_info=path_info, method='POST',
                              args={'action': 'new', 'attachment': upload})

            self.assertTrue(module.match_request(req))
            with self.assertRaises(TracError) as cm:
                module.process_request(req)
        self.assertEqual("Can't upload empty file", str(cm.exception))

    def test_post_request_exceeding_max_size_raises_exception(self):
        """TracError is raised for file exceeding max size"""
        self.env.config.set('attachment', 'max_size', 10)
        module = AttachmentModule(self.env)
        path_info = '/attachment/parent_realm/parent_id'
        with tempfile.NamedTemporaryFile('w+b', dir=self.env.path) as file_:
            file_.write(b' ' * (module.max_size + 1))
            file_.flush()
            upload = Mock(filename=file_.name, file=file_)
            req = MockRequest(self.env, path_info=path_info, method='POST',
                              args={'action': 'new', 'attachment': upload})

            self.assertTrue(module.match_request(req))
            with self.assertRaises(TracError) as cm:
                module.process_request(req)
        self.assertEqual("Maximum attachment size: 10 bytes",
                         str(cm.exception))

    def test_attachment_parent_realm_raises_exception(self):
        """TracError is raised when 'attachment' is the resource parent
        realm.
        """
        path_info = '/attachment/attachment/parent_id/attachment_id'
        req = MockRequest(self.env, path_info=path_info)
        module = AttachmentModule(self.env)

        self.assertTrue(module.match_request(req))
        with self.assertRaises(TracError):
            module.process_request(req)

    def test_resource_doesnt_exist(self):
        """Non-existent resource returns False from resource_exists."""
        parent = Resource('parent_realm', 'parent_id')
        self.assertTrue(resource_exists(self.env, parent))
        r = parent.child('attachment', 'file.txt')
        self.assertFalse(resource_exists(self.env, r))

    def test_download_zip(self):
        att = Attachment(self.env, 'parent_realm', 'parent_id')
        att.description = 'Bláh błah'
        att.insert('föö.txt', io.BytesIO(b'foo'), 3,
                   datetime(2016, 9, 23, 12, 34, 56, tzinfo=utc))
        att = Attachment(self.env, 'parent_realm', 'parent_id')
        att.insert('bar.jpg', io.BytesIO(b'bar'), 3,
                   datetime(2016, 12, 14, 23, 56, 30, tzinfo=utc))
        module = AttachmentModule(self.env)
        req = MockRequest(self.env, args={'format': 'zip'},
                          path_info='/attachment/parent_realm/parent_id/')

        self.assertTrue(module.match_request(req))
        self.assertRaises(RequestDone, module.process_request, req)
        z = zipfile.ZipFile(req.response_sent, 'r')
        self.assertEqual(['bar.jpg', 'föö.txt'],
                         sorted(i.filename for i in z.infolist()))

        zinfo = z.getinfo('föö.txt')
        self.assertEqual(b'foo', z.read('föö.txt'))
        self.assertEqual(3, zinfo.file_size)
        self.assertEqual((2016, 9, 23, 12, 34, 56), zinfo.date_time)
        self.assertEqual('Bláh błah'.encode('utf-8'), zinfo.comment)

        zinfo = z.getinfo('bar.jpg')
        self.assertEqual(b'bar', z.read('bar.jpg'))
        self.assertEqual(3, zinfo.file_size)
        self.assertEqual((2016, 12, 14, 23, 56, 30), zinfo.date_time)
        self.assertEqual(b'', zinfo.comment)

    def test_single_attachment_zip_opens_the_file_once(self):
        attachment = Attachment(self.env, 'parent_realm', 'parent_id')
        attachment.insert('sample.txt', io.BytesIO(b'payload'), 7)
        module = AttachmentModule(self.env)
        path = '/attachment/parent_realm/parent_id/sample.txt'
        req = MockRequest(self.env, args={'format': 'zip'}, path_info=path)
        self.assertTrue(module.match_request(req))
        with unittest.mock.patch.object(Attachment, 'open', autospec=True,
                                        side_effect=Attachment.open) as file_open, \
                unittest.mock.patch.object(Mimeview, 'get_mimetype') as mime:
            self.assertRaises(RequestDone, module.process_request, req)
            self.assertEqual(1, file_open.call_count)
            mime.assert_not_called()
        with zipfile.ZipFile(req.response_sent) as archive:
            self.assertEqual(['sample.txt'], archive.namelist())
            self.assertEqual(b'payload', archive.read('sample.txt'))

        os.unlink(attachment.path)
        req = MockRequest(self.env, args={'format': 'zip'}, path_info=path)
        self.assertTrue(module.match_request(req))
        self.assertRaises(ResourceNotFound, module.process_request, req)
        self.assertEqual([], req.status_sent)

    def test_preview_valid_xhtml(self):
        chrome = Chrome(self.env)
        module = AttachmentModule(self.env)

        def render(attachment):
            path_info = '/attachment/%s/%s/%s' % (attachment.parent_realm,
                                                  attachment.parent_id,
                                                  attachment.filename)
            req = MockRequest(self.env, path_info=path_info)
            self.assertTrue(module.match_request(req))
            template, data = module.process_request(req)
            return chrome.render_template(req, template, data,
                                          {'fragment': True})

        # empty file
        attachment = Attachment(self.env, 'parent_realm', 'parent_id')
        attachment.insert('empty', io.BytesIO(), 0, 1)
        result = render(attachment)
        self.assertIn(b'<strong>(The file is empty)</strong>', result)
        xml = minidom.parseString(result)

        # text file
        attachment = Attachment(self.env, 'parent_realm', 'parent_id')
        attachment.insert('foo.txt', io.BytesIO(b'text'), 4, 1)
        result = render(attachment)
        self.assertIn(b'<tr><th id="L1"><a href="#L1">1</a></th>'
                      b'<td>text</td></tr>', result)
        xml = minidom.parseString(result)

        # preview unavailable
        attachment = Attachment(self.env, 'parent_realm', 'parent_id')
        attachment.insert('foo.dat', io.BytesIO(b'\x00\x00\x01\xb3'), 4, 1)
        result = render(attachment)
        self.assertIn(b'<strong>HTML preview not available</strong>', result)
        xml = minidom.parseString(result)


class _DenyingPerm(object):
    """Permission cache stub that rejects every `require()` call."""

    def __call__(self, resource):
        return self

    def require(self, action, message=None):
        raise PermissionError(action)


class AttachmentXhrUploadTestCase(unittest.TestCase):
    """Tests for the XMLHttpRequest (drag-and-drop) upload path."""

    def setUp(self):
        self.env = EnvironmentStub(enable=('trac.*', ResourceManagerStub,))
        self.env.path = mkdtemp()

    def tearDown(self):
        self.env.reset_db_and_disk()

    def _make_request(self, args, xhr=True, drag_and_drop=True, perm=None):
        path_info = '/attachment/parent_realm/parent_id'
        if drag_and_drop:
            args = dict(args, attachment_dnd='1')
        req = MockRequest(self.env, path_info=path_info, method='POST',
                          args=args)
        if xhr:
            req.environ['HTTP_X_REQUESTED_WITH'] = 'XMLHttpRequest'
        if perm is not None:
            req.callbacks['perm'] = lambda req: perm
        return req

    def _process(self, req):
        module = AttachmentModule(self.env)
        self.assertTrue(module.match_request(req))
        with self.assertRaises(RequestDone):
            module.process_request(req)
        status = req.status_sent[0]
        body = json.loads(req.response_sent.getvalue().decode('utf-8'))
        return status, body

    def test_xhr_upload_saves_attachment_and_answers_json(self):
        with tempfile.NamedTemporaryFile('w+b', dir=self.env.path) as file_:
            file_.write(b'attached data')
            file_.flush()
            file_.seek(0)
            upload = Mock(filename=file_.name, file=file_)
            req = self._make_request({'action': 'new', 'attachment': upload})
            status, body = self._process(req)
            saved = list(Attachment.select(self.env, 'parent_realm',
                                           'parent_id'))
        self.assertTrue(status.startswith('200'))
        self.assertTrue(body['ok'])
        self.assertTrue(body['filename'])
        self.assertIn('/attachment/', body['href'])
        self.assertIn('/raw-attachment/', body['raw_href'])
        self.assertEqual(1, len(saved))

    def test_xhr_upload_without_file_answers_400_json(self):
        req = self._make_request({'action': 'new'})
        status, body = self._process(req)
        self.assertTrue(status.startswith('400'))
        self.assertEqual({'ok': False, 'message': 'No file uploaded'}, body)

    def test_xhr_upload_empty_file_answers_400_json(self):
        with tempfile.NamedTemporaryFile('rb', dir=self.env.path) as file_:
            upload = Mock(filename=file_.name, file=file_)
            req = self._make_request({'action': 'new', 'attachment': upload})
            status, body = self._process(req)
        self.assertTrue(status.startswith('400'))
        self.assertFalse(body['ok'])
        self.assertEqual("Can't upload empty file", body['message'])

    def test_xhr_upload_exceeding_max_size_answers_400_json(self):
        self.env.config.set('attachment', 'max_size', 10)
        with tempfile.NamedTemporaryFile('w+b', dir=self.env.path) as file_:
            file_.write(b' ' * 11)
            file_.flush()
            upload = Mock(filename=file_.name, file=file_)
            req = self._make_request({'action': 'new', 'attachment': upload})
            status, body = self._process(req)
        self.assertTrue(status.startswith('400'))
        self.assertFalse(body['ok'])
        self.assertTrue(body['message'].startswith('Maximum attachment size'))

    def test_xhr_upload_without_create_permission_answers_403_json(self):
        with tempfile.NamedTemporaryFile('w+b', dir=self.env.path) as file_:
            file_.write(b'data')
            file_.flush()
            upload = Mock(filename=file_.name, file=file_)
            req = self._make_request({'action': 'new', 'attachment': upload},
                                     perm=_DenyingPerm())
            status, body = self._process(req)
        self.assertTrue(status.startswith('403'))
        self.assertFalse(body['ok'])

    def test_xhr_upload_with_description_and_replace(self):
        for index in range(2):
            with tempfile.NamedTemporaryFile('w+b',
                                             dir=self.env.path) as file_:
                file_.write(b'data%d' % index)
                file_.seek(0)
                upload = Mock(filename='inline.txt', file=file_)
                args = {'action': 'new', 'attachment': upload,
                        'description': 'inline description' if not index
                                       else '',
                        'author': 'joe'}
                if index:
                    args['replace'] = 'on'
                status, body = self._process(self._make_request(args))
            self.assertTrue(status.startswith('200'), status)
            self.assertTrue(body['ok'])
        attachments = list(Attachment.select(self.env, 'parent_realm',
                                             'parent_id'))
        self.assertEqual(1, len(attachments))
        self.assertEqual('inline.txt', attachments[0].filename)
        self.assertEqual('inline description', attachments[0].description)
        self.assertEqual('joe', attachments[0].author)
        with attachments[0].open() as f:
            self.assertEqual(b'data1', f.read())

    def _original_replacement_fixture(self):
        original = Attachment(self.env, 'parent_realm', 'parent_id')
        original.description = 'original'
        original.author = 'joe'
        original.insert('notes.txt', io.BytesIO(b'old'), 3)
        return original

    def _replacement_request(self, xhr):
        upload = Mock(filename='notes.txt', file=io.BytesIO(b'new!'))
        return self._make_request({'action': 'new', 'attachment': upload,
                                   'description': 'replacement',
                                   'author': 'alice', 'replace': 'on'}, xhr=xhr)

    def _assert_original_unchanged(self, original):
        saved = list(Attachment.select(self.env, 'parent_realm', 'parent_id'))
        self.assertEqual(['notes.txt'], [a.filename for a in saved])
        self.assertEqual(original.description, saved[0].description)
        self.assertEqual(original.author, saved[0].author)
        self.assertEqual(original.size, saved[0].size)
        self.assertEqual(original.date, saved[0].date)
        with saved[0].open() as f:
            self.assertEqual(b'old', f.read())
        self.assertEqual([os.path.basename(original.path)],
                         os.listdir(os.path.dirname(original.path)))

    def _assert_replacement_failed(self, req, xhr):
        if xhr:
            status, body = self._process(req)
            self.assertTrue(status.startswith('400'), status)
            self.assertFalse(body['ok'])
        else:
            module = AttachmentModule(self.env)
            self.assertTrue(module.match_request(req))
            with self.assertRaises(TracError):
                module.process_request(req)

    def test_replace_keeps_original_if_write_or_switch_fails(self):
        original = self._original_replacement_fixture()
        def write_fails(source, expected, target):
            target.write(b'partial')
            raise OSError('synthetic write error')
        for xhr in (True, False):
            for point, failure in (
                    ('trac.attachment_storage.copy_sized', write_fails),
                    ('trac.attachment.os.fsync', OSError('disk full')),
                    ('trac.attachment.os.replace', OSError('file busy'))):
                with self.subTest(xhr=xhr, point=point):
                    req = self._replacement_request(xhr)
                    with unittest.mock.patch(point, side_effect=failure):
                        self._assert_replacement_failed(req, xhr)
                    self._assert_original_unchanged(original)

    def test_replace_keeps_original_if_metadata_update_fails(self):
        original = self._original_replacement_fixture()
        execute = IterableCursor.execute

        def fail_update(cursor, query, args=None):
            if query.strip().startswith('UPDATE attachment'):
                raise OSError('synthetic DB error')
            return execute(cursor, query, args)

        for xhr in (True, False):
            with self.subTest(xhr=xhr):
                with unittest.mock.patch.object(IterableCursor, 'execute',
                                                fail_update):
                    self._assert_replacement_failed(
                        self._replacement_request(xhr), xhr)
                self._assert_original_unchanged(original)

    def test_replace_keeps_original_if_backup_fails(self):
        original = self._original_replacement_fixture()
        for xhr in (True, False):
            with self.subTest(xhr=xhr):
                with unittest.mock.patch('trac.attachment.os.link',
                                         side_effect=OSError('no hard links')), \
                        unittest.mock.patch('trac.attachment.shutil.copystat',
                                            side_effect=OSError('disk full')):
                    self._assert_replacement_failed(
                        self._replacement_request(xhr), xhr)
                self._assert_original_unchanged(original)

    def test_replace_retains_original_if_commit_outcome_is_unknown(self):
        original = self._original_replacement_fixture()
        exit_transaction = TransactionContextManager.__exit__

        # The commit completed, but its result could not be received. Do not
        # put the old file over the newly committed metadata in this case.
        def lose_commit_response(context, et, ev, tb):
            exit_transaction(context, et, ev, tb)
            if context.db is not None and et is None:
                raise OSError('synthetic lost commit response')

        with unittest.mock.patch.object(TransactionContextManager, '__exit__',
                                        lose_commit_response):
            status, body = self._process(self._replacement_request(True))
        self.assertTrue(status.startswith('400'), status)
        self.assertIn('Could not confirm replacement', body['message'])
        saved = Attachment(self.env, 'parent_realm', 'parent_id', 'notes.txt')
        self.assertEqual('replacement', saved.description)
        self.assertEqual('alice', saved.author)
        with saved.open() as f:
            self.assertEqual(b'new!', f.read())
        directory = os.path.dirname(saved.path)
        recovery, = [os.path.join(directory, name)
                     for name in os.listdir(directory)
                     if name.startswith('.replace-')]
        with open(os.path.join(recovery, 'original'), 'rb') as f:
            self.assertEqual(b'old', f.read())
        with open(os.path.join(recovery, 'metadata.json'), encoding='utf-8') as f:
            metadata = json.load(f)
        self.assertEqual('original', metadata['description'])
        self.assertEqual('joe', metadata['author'])
        self.assertEqual(3, metadata['size'])
        self.assertEqual('notes.txt', metadata['filename'])

    def _fail_commit(self):
        """Fail the first commit, leaving its transaction open."""
        exit_transaction = TransactionContextManager.__exit__
        failed = []

        def fail_commit(context, et, ev, tb):
            if context.db is not None and et is None and not failed:
                failed.append(True)
                context.dbmgr._transaction_local.wdb = None
                raise OSError('synthetic commit failure')
            exit_transaction(context, et, ev, tb)

        return unittest.mock.patch.object(TransactionContextManager,
                                          '__exit__', fail_commit)

    def test_replace_keeps_original_if_commit_fails(self):
        original = self._original_replacement_fixture()
        for xhr in (True, False):
            for hard_links in (True, False):
                with self.subTest(xhr=xhr, hard_links=hard_links):
                    link = unittest.mock.patch(
                        'trac.attachment.os.link',
                        side_effect=None if hard_links else OSError('no link'),
                        wraps=os.link if hard_links else None)
                    with link, self._fail_commit():
                        self._assert_replacement_failed(
                            self._replacement_request(xhr), xhr)
                    self._assert_original_unchanged(original)

    def test_replace_removes_new_file_if_commit_fails_without_original(self):
        original = self._original_replacement_fixture()
        os.unlink(original.path)
        with self._fail_commit():
            self._assert_replacement_failed(self._replacement_request(True),
                                            True)
        self.assertEqual(original.date,
                         Attachment(self.env, original.resource).date)
        self.assertEqual([], os.listdir(os.path.dirname(original.path)))

    def test_replace_retains_recovery_if_rollback_cannot_be_confirmed(self):
        original = self._original_replacement_fixture()
        with self._fail_commit(), \
                unittest.mock.patch('trac.db.util.ConnectionWrapper.rollback',
                                    create=True,
                                    side_effect=OSError('connection lost')):
            status, body = self._process(self._replacement_request(True))
        self.assertTrue(status.startswith('400'), status)
        self.assertIn('Could not confirm replacement', body['message'])
        directory = os.path.dirname(original.path)
        recovery, = [os.path.join(directory, name)
                     for name in os.listdir(directory)
                     if name.startswith('.replace-')]
        with open(os.path.join(recovery, 'original'), 'rb') as f:
            self.assertEqual(b'old', f.read())
        self.assertTrue(os.path.isfile(os.path.join(recovery,
                                                    'metadata.json')))
        # Both versions are preserved, and no blind rollback of the file is
        # attempted.
        with open(original.path, 'rb') as f:
            self.assertEqual(b'new!', f.read())

    def test_replace_rejects_nested_transaction(self):
        original = self._original_replacement_fixture()
        replacement = Attachment(self.env, original.resource)
        replacement.description = 'replacement'
        with self.env.db_transaction:
            with self.assertRaisesRegex(TracError,
                                        'inside another database transaction'):
                replacement._replace(original, io.BytesIO(b'new!'), 4)
        self._assert_original_unchanged(original)

    def test_replace_normal_form_success(self):
        original = self._original_replacement_fixture()
        module = AttachmentModule(self.env)
        req = self._replacement_request(False)
        self.assertTrue(module.match_request(req))
        with self.assertRaises(RequestDone):
            module.process_request(req)
        self.assertTrue(req.status_sent[0].startswith('303') or
                        req.status_sent[0].startswith('302'), req.status_sent)
        saved = Attachment(self.env, original.resource)
        self.assertEqual('replacement', saved.description)
        self.assertEqual('alice', saved.author)
        with saved.open() as f:
            self.assertEqual(b'new!', f.read())

    def test_replace_rejects_stale_record(self):
        original = self._original_replacement_fixture()
        stale = Attachment(self.env, original.resource)
        self.env.db_transaction(
            "UPDATE attachment SET time=time+1 WHERE type=%s AND id=%s "
            "AND filename=%s", (stale.parent_realm, stale.parent_id,
                                stale.filename))
        updated = Attachment(self.env, original.resource)
        replacement = Attachment(self.env, original.resource)
        replacement.description = 'replacement'
        with self.assertRaisesRegex(TracError, 'attachment changed'):
            replacement._replace(stale, io.BytesIO(b'new!'), 4)
        self._assert_original_unchanged(updated)

    def test_replace_copy_fallback_and_listener_failure(self):
        original = self._original_replacement_fixture()
        listener = unittest.mock.Mock()
        listener.attachment_deleted.side_effect = RuntimeError('listener error')
        with unittest.mock.patch('trac.attachment.os.link',
                                 side_effect=OSError('no hard links')), \
                unittest.mock.patch.object(AttachmentModule,
                                           'change_listeners', [listener]):
            status, body = self._process(self._replacement_request(True))
        self.assertTrue(status.startswith('200'), status)
        self.assertTrue(body['ok'])
        listener.attachment_deleted.assert_called_once()
        listener.attachment_added.assert_called_once()
        saved = Attachment(self.env, original.resource)
        self.assertEqual('replacement', saved.description)
        self.assertEqual('alice', saved.author)
        self.assertEqual(4, saved.size)
        with saved.open() as f:
            self.assertEqual(b'new!', f.read())
        self.assertEqual([os.path.basename(saved.path)],
                         os.listdir(os.path.dirname(saved.path)))

    def test_replace_with_no_previous_file_and_normal_duplicate(self):
        for replace, expected in (('on', 'notes.txt'), ('', 'notes.2.txt')):
            upload = Mock(filename='notes.txt', file=io.BytesIO(b'notes'))
            req = self._make_request({'action': 'new', 'attachment': upload,
                                      'replace': replace})
            status, body = self._process(req)
            self.assertTrue(status.startswith('200'), status)
            self.assertEqual(expected, body['filename'])

    def test_new_form_page_loads_drop_script(self):
        req = MockRequest(self.env, path_info='/attachment/parent_realm/'
                                              'parent_id/',
                          method='GET', args={'action': 'new'})
        module = AttachmentModule(self.env)
        self.assertTrue(module.match_request(req))
        template, data = module.process_request(req)
        self.assertEqual('attachment.html', template)
        self.assertEqual('new', data['mode'])
        urls = [script['attrs']['src']
                for script in req.chrome['scripts']]
        names = [url.rsplit('/', 1)[-1] for url in urls]
        self.assertLess(names.index('attachment_image.js'),
                        names.index('attachment_form_dnd.js'))
        self.assertEqual(module.max_size, data['max_size'])

    def test_form_redisplayed_after_validation_error_loads_drop_script(self):
        class Rejecter(object):
            def validate_attachment(self, req, attachment):
                yield None, 'rejected'

        module = AttachmentModule(self.env)
        with tempfile.NamedTemporaryFile('w+b', dir=self.env.path) as file_:
            file_.write(b'data')
            file_.flush()
            upload = Mock(filename=file_.name, file=file_)
            req = MockRequest(self.env, path_info='/attachment/parent_realm/'
                                                  'parent_id/',
                              method='POST',
                              args={'action': 'new', 'attachment': upload})
            self.assertTrue(module.match_request(req))
            with unittest.mock.patch.object(AttachmentModule, 'manipulators',
                                            [Rejecter()]):
                template, data = module.process_request(req)
        self.assertEqual('new', data['mode'])
        urls = [script['attrs']['src']
                for script in req.chrome['scripts']]
        names = [url.rsplit('/', 1)[-1] for url in urls]
        self.assertLess(names.index('attachment_image.js'),
                        names.index('attachment_form_dnd.js'))
        self.assertEqual(module.max_size, data['max_size'])

    def test_other_uploads_still_redirect(self):
        module = AttachmentModule(self.env)
        for xhr, drag_and_drop in ((False, False), (True, False),
                                   (False, True)):
            with self.subTest(xhr=xhr, drag_and_drop=drag_and_drop), \
                    tempfile.NamedTemporaryFile('w+b',
                                                 dir=self.env.path) as file_:
                file_.write(b'data')
                file_.flush()
                file_.seek(0)
                upload = Mock(filename=file_.name, file=file_)
                req = self._make_request(
                    {'action': 'new', 'attachment': upload}, xhr=xhr,
                    drag_and_drop=drag_and_drop)
                self.assertTrue(module.match_request(req))
                with self.assertRaises(RequestDone):
                    module.process_request(req)
                self.assertTrue(req.status_sent[0].startswith('303'))


class LegacyAttachmentPolicyTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(enable=('trac.attachment.*', 'trac.perm.*',
                                           ResourceManagerStub),
                                   path=mkdtemp())
        self.env.config.set('trac', 'permission_policies',
                            'DefaultPermissionPolicy,LegacyAttachmentPolicy')
        self.policy = LegacyAttachmentPolicy(self.env)

    def tearDown(self):
        self.env.reset_db_and_disk()

    def _insert_attachment(self, author):
        parent_resource = Resource('parent_realm', 'parent_id')
        att = Attachment(self.env, 'parent_realm', 'parent_id')
        att.author = author
        att.insert('file.txt', io.BytesIO(b'x'), 1)
        return Resource('attachment', 'file.txt', parent=parent_resource)

    def test_authenticated_can_delete_own_attachments(self):
        """Authenticated user can delete their own attachments."""
        resource = self._insert_attachment(author='user1')
        perm_cache = PermissionCache(self.env, 'user1', resource)
        action = 'ATTACHMENT_DELETE'

        self.assertIn(action, perm_cache)
        self.assertTrue(self.policy.check_permission(
            action, perm_cache.username, resource, perm_cache))

    def test_authenticated_cannot_delete_other_attachments(self):
        """Authenticated user cannot delete other attachments."""
        resource = self._insert_attachment(author='user1')
        perm_cache = PermissionCache(self.env, 'user2', resource)
        action = 'ATTACHMENT_DELETE'

        self.assertNotIn(action, perm_cache)
        self.assertIsNone(self.policy.check_permission(
            action, perm_cache.username, resource, perm_cache))

    def test_anonymous_cannot_delete_attachments(self):
        """Anonymous user cannot delete attachments."""
        resource = self._insert_attachment(author='anonymous')
        perm_cache = PermissionCache(self.env, 'anonymous', resource)
        action = 'ATTACHMENT_DELETE'

        self.assertNotIn(action, perm_cache)
        self.assertIsNone(self.policy.check_permission(
            action, perm_cache.username, resource, perm_cache))


class TracAdminTestCase(TracAdminTestCaseBase):
    """
    Tests the output of trac-admin and is meant to be used with
    .../trac/tests.py.
    """

    expected_results_filename = 'attachment-console-tests.txt'

    def setUp(self):
        self.env = EnvironmentStub(default_data=True, enable=('trac.*',),
                                   disable=('trac.tests.*',))
        self.env.path = mkdtemp()
        self.admin = TracAdmin()
        self.admin.env_set('', self.env)
        self.datetime = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
        with self.env.db_transaction as db:
            db("INSERT INTO wiki (name,version) VALUES ('WikiStart',1)")
            db("INSERT INTO wiki (name,version) VALUES ('SomePage',1)")
            db("INSERT INTO ticket (id) VALUES (42)")
            db("INSERT INTO ticket (id) VALUES (43)")
            db("INSERT INTO attachment VALUES (%s,%s,%s,%s,%s,%s,%s)",
               ('ticket', '43', 'foo.txt', 8, to_utimestamp(self.datetime),
                'A comment', 'joe'))

    def tearDown(self):
        self.env.reset_db_and_disk()

    def test_attachment_list(self):
        """Attachment list command."""
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)
        rv, output = self.execute('attachment list wiki:SomePage')
        self.assertEqual(0, rv, output)
        self.assertExpectedResult(output, {
            'date': format_datetime(attachment.date, console_datetime_format)
        })

    def test_attachment_list_empty(self):
        """Attachment list command with no output."""
        rv, output = self.execute('attachment list wiki:WikiStart')
        self.assertEqual(0, rv, output)
        self.assertExpectedResult(output)

    def test_attachment_add_nonexistent_resource(self):
        """Error raised when adding an attachment to a non-existent resource.
        """
        rv, output = self.execute('attachment add wiki:NonExistentPage "%s"'
                                  % __file__)
        self.assertEqual(2, rv, output)
        self.assertExpectedResult(output)

    def test_attachment_rename(self):
        """Rename attachment."""
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)

        rv, output = self.execute('attachment move wiki:SomePage foo.txt '
                                  'wiki:SomePage bar.txt')
        self.assertEqual(0, rv, output)
        self.assertEqual('', output)
        rv, output = self.execute('attachment list wiki:SomePage')
        self.assertEqual(0, rv, output)
        self.assertExpectedResult(output, {
            'date': format_datetime(attachment.date, console_datetime_format)
        })

    def test_attachment_reparent(self):
        """Reparent attachment to another resource."""
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)

        rv, output = self.execute('attachment move wiki:SomePage foo.txt '
                                  'wiki:WikiStart foo.txt')
        self.assertEqual(0, rv, output)
        self.assertEqual('', output)
        rv, output = self.execute('attachment list wiki:SomePage')
        self.assertEqual(0, rv, output)
        rv, output = self.execute('attachment list wiki:WikiStart')
        self.assertEqual(0, rv, output)
        self.assertExpectedResult(output, {
            'date': format_datetime(attachment.date, console_datetime_format)
        })

    def test_attachment_move_nonexistent_resource(self):
        """Error raised when reparenting attachment to another resource."""
        attachment = Attachment(self.env, 'wiki', 'SomePage')
        attachment.insert('foo.txt', io.BytesIO(), 0)

        rv, output = self.execute('attachment move wiki:SomePage foo.txt '
                                  'wiki:NonExistentPage foo.txt')
        self.assertEqual(2, rv, output)
        self.assertExpectedResult(output)


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(AttachmentTestCase))
    suite.addTest(makeSuite(AttachmentModuleTestCase))
    suite.addTest(makeSuite(AttachmentXhrUploadTestCase))
    suite.addTest(makeSuite(LegacyAttachmentPolicyTestCase))
    suite.addTest(makeSuite(TracAdminTestCase))
    return suite

if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
