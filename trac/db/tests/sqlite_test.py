# -*- coding: utf-8 -*-
#
# Copyright (C) 2015-2026 Edgewall Software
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

from contextlib import closing
import io
import os
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from trac.admin.console import TracAdmin
from trac.admin.test import TracAdminTestCaseBase
from trac.config import ConfigurationError
from trac.core import TracError
from trac.db.api import DatabaseManager
from trac.db.schema import Column, Index, Table
from trac.db.sqlite_backend import sqlite, sqlite_version
from trac.env import Environment
from trac.test import EnvironmentStub, MockRequest, get_dburi, makeSuite, \
                      mkdtemp, rmtree
from trac.util import copytree, translation


class DatabaseFileTestCase(unittest.TestCase):

    stdout = None
    stderr = None
    devnull = None

    @classmethod
    def setUpClass(cls):
        cls.stdout = sys.stdout
        cls.stderr = sys.stderr
        cls.devnull = io.open(os.devnull, 'w', encoding='utf-8')
        sys.stdout = sys.stderr = cls.devnull

    @classmethod
    def tearDownClass(cls):
        cls.devnull.close()
        sys.stdout = cls.stdout
        sys.stderr = cls.stderr

    def setUp(self):
        self.env_path = mkdtemp()
        self.db_path = os.path.join(self.env_path, 'db', 'trac.db')
        self.env = None

    def tearDown(self):
        if self.env:
            self.env.shutdown()
        rmtree(self.env_path)

    def _create_env(self):
        env = Environment(self.env_path, create=True)
        env.shutdown()

    def _db_query(self, env):
        with env.db_query as db:
            db("SELECT name FROM " + db.quote('system'))

    def test_missing_tracdb(self):
        self._create_env()
        os.remove(self.db_path)
        self.env = Environment(self.env_path)
        try:
            self._db_query(self.env)
            self.fail('ConfigurationError not raised')
        except ConfigurationError as e:
            self.assertIn('Database "', str(e))
            self.assertIn('" not found.', str(e))

    @unittest.skipIf(os.name == 'posix' and os.getuid() == 0,
                     'For root, os.access() always returns True')
    def test_no_permissions(self):
        self._create_env()
        os.chmod(self.db_path, 0o444)
        self.env = Environment(self.env_path)
        try:
            self._db_query(self.env)
            self.fail('ConfigurationError not raised')
        except ConfigurationError as e:
            self.assertIn('requires read _and_ write permissions', str(e))

    def test_error_with_lazy_translation(self):
        self._create_env()
        os.remove(self.db_path)
        self.env = Environment(self.env_path)
        req = MockRequest(self.env, authname='trac_auth=1234567890')
        translation.make_activable(lambda: req.locale, self.env.path)
        try:
            self._db_query(self.env)
            self.fail('ConfigurationError not raised')
        except ConfigurationError as e:
            message = str(e)
            self.assertIn('Database "', message)
            self.assertIn('" not found.', message)
        finally:
            translation.deactivate()


class SQLiteAdminTestCase(TracAdminTestCaseBase):

    def setUp(self):
        self.env = Environment(mkdtemp(), create=True, default_data=False,
                               options=[('trac', 'database',
                                         'sqlite:db/trac.db?timeout=0')])
        self.path = os.path.join(self.env.path, 'db', 'trac.db')
        self.admin = TracAdmin()
        self.admin.env_set(self.env.path, self.env)
        with self.env.db_transaction as db:
            db('CREATE TABLE sample (id INTEGER PRIMARY KEY, data BLOB)')
            db('INSERT INTO sample VALUES (1, zeroblob(524288))')
            db("INSERT INTO sample VALUES (2, 'kept')")
            db('DELETE FROM sample WHERE id=1')

    def tearDown(self):
        self.env.shutdown()
        rmtree(self.env.path)

    def _stats(self):
        rv, output = self.execute('sqlite stats')
        self.assertEqual(0, rv, output)
        return dict(line.split('=', 1) for line in output.splitlines())

    def test_stats_then_vacuum(self):
        with open(self.path, 'rb') as f:
            original = f.read()
        stats = self._stats()
        self.assertTrue(os.path.samefile(self.path, stats['database']))
        self.assertEqual(len(original), int(stats['database_bytes']))
        self.assertEqual(len(original), int(stats['logical_bytes']))
        self.assertEqual(0, int(stats['wal_bytes']))
        self.assertGreater(int(stats['freelist_count']), 0)
        self.assertEqual(int(stats['freelist_bytes']),
                         int(stats['page_size']) *
                         int(stats['freelist_count']))
        for args in ('', ' --no', ' --yes extra'):
            rv, output = self.execute('sqlite vacuum' + args)
            self.assertEqual(2, rv, output)
        with open(self.path, 'rb') as f:
            self.assertEqual(original, f.read())
        rv, output = self.execute('sqlite vacuum --yes')
        self.assertEqual(0, rv, output)
        self.assertIn('VACUUM completed.', output)
        self.assertEqual(2, output.count('logical_bytes='))
        self.assertLess(os.path.getsize(self.path), len(original))
        self.assertEqual('0', self._stats()['freelist_count'])
        self.assertEqual([(2, 'kept')],
                         self.env.db_query('SELECT * FROM sample'))

    def test_hotcopy_includes_committed_wal_data_only(self):
        self.env.shutdown()
        self.env.config.set('trac', 'database', 'sqlite:db/trac.db')
        with TemporaryDirectory() as tmp, \
                closing(sqlite.connect(self.path)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute('PRAGMA wal_autocheckpoint=0')
            writer.execute("INSERT INTO sample VALUES (3, 'committed')")
            writer.commit()
            dest = os.path.join(tmp, 'backup')
            rv, output = self.execute('hotcopy "%s"' % dest)
            self.assertEqual(0, rv, output)
            self.assertGreater(os.path.getsize(self.path + '-wal'), 0)
            directory = os.path.join(dest, 'db')
            self.assertEqual(['trac.db'], os.listdir(directory))
            snapshot = os.path.join(directory, 'trac.db')
            with closing(sqlite.connect(snapshot)) as restored:
                self.assertEqual([(2, 'kept'), (3, 'committed')],
                                 restored.execute('SELECT * FROM sample '
                                                  'ORDER BY id').fetchall())
                self.assertEqual(('ok',), restored.execute(
                    'PRAGMA integrity_check').fetchone())

    def test_hotcopy_with_connection_parameters(self):
        self.env.shutdown()
        with TemporaryDirectory() as tmp, \
                closing(sqlite.connect(self.path)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute("INSERT INTO sample VALUES (3, 'committed')")
            writer.commit()
            for no_db in (False, True):
                with self.subTest(no_database=no_db):
                    dest = os.path.join(tmp, 'files' if no_db else 'all')
                    cmd = 'hotcopy "%s"' % dest
                    if no_db:
                        cmd += ' --no-database'
                    rv, output = self.execute(cmd)
                    self.assertEqual(0, rv, output)
                    self.assertTrue(os.path.isfile(os.path.join(
                        dest, 'conf', 'trac.ini')))
                    self.assertEqual([] if no_db else ['trac.db'],
                                     os.listdir(os.path.join(dest, 'db')))

    def _assert_nested_hotcopy_rejected(self, dest, options):
        # Guard against copying the copy if the check is ever removed.
        with patch('trac.env.copytree') as copy:
            rv, output = self.execute('hotcopy "%s"%s' % (dest, options))
        self.assertNotEqual(0, rv, output)
        self.assertIn('outside the source environment', output)
        copy.assert_not_called()
        self.assertFalse(os.path.lexists(dest))

    def test_hotcopy_rejects_nested_destination_before_copy(self):
        parent = os.path.join(self.env.path, 'backups')
        os.mkdir(parent)
        # Holding a separate writer ensures the rejection is before the
        # hotcopy lock; this environment uses a zero SQLite busy timeout.
        with closing(sqlite.connect(self.path)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            for options in ('', ' --no-database'):
                with self.subTest(options=options):
                    self._assert_nested_hotcopy_rejected(
                        os.path.join(parent, 'today'), options)

    def test_hotcopy_to_new_directory_in_source(self):
        # Nothing is copied twice: the environment is listed before the
        # destination, or its missing parent, is created there.
        for dest in ('today', os.path.join('backups', 'today')):
            for no_db in (False, True):
                with self.subTest(dest=dest, no_db=no_db):
                    path = os.path.join(self.env.path, dest)
                    top = os.path.join(self.env.path, dest.split(os.sep)[0])
                    expected = sorted(os.listdir(self.env.path))
                    try:
                        rv, output = self.execute(
                            'hotcopy "%s"%s' %
                            (path, ' --no-database' if no_db else ''))
                        self.assertEqual(0, rv, output)
                        self.assertEqual(expected, sorted(os.listdir(path)))
                        self.assertEqual([] if no_db else ['trac.db'],
                                         os.listdir(os.path.join(path, 'db')))
                    finally:
                        shutil.rmtree(top, ignore_errors=True)

    def test_nested_hotcopy_parent_created_during_preflight(self):
        # Two jobs can pass preflight while their common parent is missing.
        # Model the first job creating it just before the second job lists
        # the environment. Stop before recursing if the guard regresses.
        listdir = os.listdir
        for options in ('', ' --no-database'):
            with self.subTest(options=options):
                parent = os.path.join(self.env.path, 'backups')
                dest = os.path.join(parent, 'second')
                root = os.fsencode(self.env.path)

                def list_entries(path):
                    if os.fsencode(path) == root and not os.path.exists(parent):
                        os.mkdir(parent)
                    if os.fsencode(path) == os.fsencode(dest):
                        raise AssertionError('Reading the hotcopy output')
                    return listdir(path)

                try:
                    with patch('os.listdir', side_effect=list_entries):
                        rv, output = self.execute('hotcopy "%s"%s' %
                                                  (dest, options))
                    self.assertTrue(os.path.isdir(parent))
                    self.assertNotEqual(0, rv, output)
                    self.assertIn('outside the source environment', output)
                    self.assertFalse(os.path.lexists(dest))
                finally:
                    shutil.rmtree(parent, ignore_errors=True)

    def test_nested_hotcopy_uses_checked_root_listing(self):
        parent = os.path.join(self.env.path, 'backups')
        dest = os.path.join(parent, 'second')
        listdir = os.listdir

        def create_parent_then_copy(*args, **kwargs):
            os.mkdir(parent)  # Another job, after the root listing.
            return copytree(*args, **kwargs)

        def guard(path):
            if os.fsencode(path) == os.fsencode(dest):
                raise AssertionError('Reading the hotcopy output')
            return listdir(path)

        with patch('trac.env.copytree', side_effect=create_parent_then_copy), \
                patch('os.listdir', side_effect=guard):
            rv, output = self.execute('hotcopy "%s"' % dest)
        self.assertEqual(0, rv, output)
        self.assertFalse(os.path.lexists(os.path.join(dest, 'backups')))
        with closing(sqlite.connect(os.path.join(dest, 'db', 'trac.db'))) as db:
            self.assertEqual([(2, 'kept')], db.execute(
                'SELECT * FROM sample').fetchall())

    @unittest.skipIf(os.name == 'nt', 'Requires symbolic links')
    def test_hotcopy_rejects_destination_linked_into_source(self):
        with TemporaryDirectory() as tmp:
            link = os.path.join(tmp, 'link')
            os.symlink(self.env.path, link)
            self._assert_nested_hotcopy_rejected(
                os.path.join(link, 'db', 'backup'), '')

    def test_hotcopy_rejects_external_database(self):
        self.env.shutdown()
        with TemporaryDirectory() as tmp:
            external = os.path.join(tmp, 'outside.db')
            shutil.copyfile(self.path, external)
            self.env.config.set('trac', 'database', 'sqlite:' + external)
            dest = os.path.join(tmp, 'backup')
            rv, output = self.execute('hotcopy "%s"' % dest)
            self.assertNotEqual(0, rv, output)
            self.assertIn('--no-database', output)
            self.assertFalse(os.path.exists(dest))
            rv, output = self.execute('hotcopy "%s" --no-database' % dest)
            self.assertEqual(0, rv, output)
            self.env.shutdown()

    @unittest.skipIf(os.name == 'nt', 'Requires symbolic links')
    def test_hotcopy_does_not_write_through_database_link(self):
        self.env.shutdown()
        os.symlink(self.path, self.path + '.link')
        self.env.config.set('trac', 'database', 'sqlite:db/trac.db.link')
        with TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, 'backup')
            rv, output = self.execute('hotcopy "%s"' % dest)
            self.assertNotEqual(0, rv, output)
            self.assertIn('--no-database', output)
            self.assertFalse(os.path.exists(dest))
            rv, output = self.execute('hotcopy "%s" --no-database' % dest)
            self.assertEqual(0, rv, output)
            self.assertEqual([], os.listdir(os.path.join(dest, 'db')))
            self.assertEqual([(2, 'kept')],
                             self.env.db_query('SELECT * FROM sample'))

    def test_backup_includes_committed_wal_data_only(self):
        self.env.shutdown()
        with closing(sqlite.connect(self.path)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute('PRAGMA wal_autocheckpoint=0')
            writer.execute("INSERT INTO sample VALUES (3, 'committed')")
            writer.commit()
            writer.execute("INSERT INTO sample VALUES (4, 'pending')")
            dest = self.env.backup()
            self.assertGreater(os.path.getsize(self.path + '-wal'), 0)
            self.assertTrue(writer.in_transaction)
            with closing(sqlite.connect(dest)) as restored:
                self.assertEqual([(2, 'kept'), (3, 'committed')],
                                 restored.execute('SELECT * FROM sample '
                                                  'ORDER BY id').fetchall())
                self.assertEqual(('ok',), restored.execute(
                    'PRAGMA integrity_check').fetchone())

    def test_locked_backup_preserves_previous_snapshot(self):
        dest = os.path.join(self.env.path, 'backup.db')
        self.assertEqual(dest, self.env.backup(dest))
        with closing(sqlite.connect(self.path)) as writer:
            writer.execute("INSERT INTO sample VALUES (3, 'later')")
            writer.commit()
            writer.execute('BEGIN EXCLUSIVE')
            with self.assertRaises(sqlite.OperationalError):
                self.env.backup(dest)
        with closing(sqlite.connect(dest)) as restored:
            self.assertEqual([(2, 'kept')],
                             restored.execute('SELECT * FROM sample').fetchall())

    def test_backup_rejects_source_and_active_wal_destination(self):
        with self.assertRaises(shutil.SameFileError):
            self.env.backup(self.path)
        dest = os.path.join(self.env.path, 'backup.db')
        with closing(sqlite.connect(dest)) as other:
            other.execute('PRAGMA journal_mode=WAL')
            other.execute('CREATE TABLE destination (id INTEGER)')
            other.commit()
            with self.assertRaises(TracError):
                self.env.backup(dest)
        with closing(sqlite.connect(dest)) as restored:
            self.assertEqual([], restored.execute(
                'SELECT * FROM destination').fetchall())

    def test_backup_to_directory(self):
        directory = os.path.join(self.env.path, 'snapshots')
        os.mkdir(directory)
        self.assertEqual(directory, self.env.backup(directory))
        dest = os.path.join(directory, os.path.basename(self.path))
        with closing(sqlite.connect(dest)) as restored:
            rows = restored.execute('SELECT * FROM sample').fetchall()
            self.assertEqual([(2, 'kept')], rows)

    @unittest.skipIf(os.name == 'nt', 'Requires symbolic links')
    def test_backup_respects_directory_alias_but_not_file_links(self):
        directory = os.path.join(self.env.path, 'snapshots')
        os.mkdir(directory)
        alias = directory + '.link'
        os.symlink(directory, alias)
        self.env.config.set('trac', 'backup_dir', alias)
        snapshot = self.env.backup()
        self.assertTrue(os.path.samefile(directory, os.path.dirname(snapshot)))
        self.assertTrue(os.path.isfile(snapshot))

        link = os.path.join(directory, os.path.basename(self.path))
        os.symlink(snapshot, link)
        missing = os.path.join(directory, 'missing')
        dangling = os.path.join(directory, 'dangling')
        os.symlink(missing, dangling)
        with patch.object(sqlite, 'connect') as connect:
            for dest in (link, directory, dangling):
                with self.subTest(dest=dest), self.assertRaises(TracError):
                    self.env.backup(dest)
            connect.assert_not_called()
        self.assertTrue(os.path.islink(link))
        self.assertFalse(os.path.exists(missing))

    def test_missing_backup_source_is_not_created(self):
        self.env.shutdown()
        os.remove(self.path)
        dest = os.path.join(self.env.path, 'backup.db')
        with self.assertRaises(sqlite.OperationalError):
            self.env.backup(dest)
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(os.path.exists(dest))

    def test_wal_report(self):
        self.env.shutdown()
        with closing(sqlite.connect(self.path)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute('INSERT INTO sample VALUES (3, zeroblob(8192))')
            writer.commit()
            size = os.path.getsize(self.path + '-wal')
            self.assertGreater(size, 0)
            stats = self._stats()
            self.assertEqual('wal', stats['journal_mode'])
            self.assertEqual(size, int(stats['wal_bytes']))
            self.assertEqual(size, os.path.getsize(self.path + '-wal'))

    @unittest.skipIf(os.name == 'posix' and os.getuid() == 0,
                     'For root, os.access() always returns True')
    def test_reject_readonly_database(self):
        self.env.shutdown()
        mode = os.stat(self.path).st_mode
        try:
            os.chmod(self.path, 0o444)
            rv, output = self.execute('sqlite vacuum --yes')
            self.assertEqual(2, rv, output)
            self.assertIn('permissions', output)
        finally:
            os.chmod(self.path, mode)

    def test_reject_other_backends_and_changed_path(self):
        self._stats()  # Reuse this interactive session's connection pool.
        other = os.path.join(self.env.path, 'other.db')
        open(other, 'wb').close()
        for uri in ('postgres://localhost/db', 'sqlite::memory:',
                    'sqlite:other.db'):
            self.env.config.set('trac', 'database', uri)
            for cmd in ('sqlite stats', 'sqlite vacuum --yes'):
                rv, output = self.execute(cmd)
                self.assertEqual(2, rv, output)
        self.assertEqual(0, os.path.getsize(other))

    def test_reject_transaction_without_rolling_back(self):
        with self.env.db_transaction as db:
            db("INSERT INTO sample VALUES (3, 'pending')")
            rv, output = self.execute('sqlite vacuum --yes')
            self.assertEqual(2, rv, output)
            self.assertIn('context already active', output)
            self.assertTrue(db.in_transaction)
            self.assertEqual([('pending',)], db('SELECT data FROM sample '
                                                'WHERE id=3'))

    def test_reject_low_space(self):
        with patch('trac.env.shutil.disk_usage') as usage:
            usage.return_value.free = 0
            rv, output = self.execute('sqlite vacuum --yes')
        self.assertEqual(2, rv, output)
        self.assertIn('free bytes', output)
        self.assertGreater(int(self._stats()['freelist_count']), 0)

    def test_busy_writer(self):
        with closing(sqlite.connect(self.path)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            rv, output = self.execute('sqlite vacuum --yes')
            self.assertEqual(2, rv, output)
            self.assertIn('locked', output)
            self.assertNotIn('VACUUM completed.', output)
        self.assertGreater(int(self._stats()['freelist_count']), 0)


class SQLiteConnectionTestCase(unittest.TestCase):

    if sqlite_version < (3, 37, 0):
        DATATYPE_INTEGER = 'integer'
        DATATYPE_TEXT = 'text'
    else:
        DATATYPE_INTEGER = 'INTEGER'
        DATATYPE_TEXT = 'TEXT'

    def setUp(self):
        self.env = EnvironmentStub()
        self.schema = [
            Table('test_simple', key='id')[
                Column('id', auto_increment=True),
                Column('username'),
                Column('email'),
                Column('enabled', type='int'),
                Column('extra'),
                Index(['username'], unique=True),
                Index(['email'], unique=False),
            ],
            Table('test_composite', key=['id', 'name'])[
                Column('id', type='int'),
                Column('name'),
                Column('value'),
                Column('enabled', type='int'),
                Index(['name', 'value'], unique=False),
                Index(['name', 'enabled'], unique=True),
            ],
        ]
        self.dbm = DatabaseManager(self.env)
        self.dbm.drop_tables(self.schema)
        self.dbm.create_tables(self.schema)
        self.dbm.insert_into_tables([
            ('test_simple',
             ('username', 'email', 'enabled'),
             [('joe', 'joe@example.org', 1), ('joé', 'joe@example.org', 0)]),
            ('test_composite',
             ('id', 'name', 'value', 'enabled'),
             [(1, 'foo', '42', 1),
              (1, 'bar', '42', 1),
              (2, 'foo', '43', 0),
              (2, 'bar', '43', 0)]),
        ])

    def tearDown(self):
        DatabaseManager(self.env).drop_tables(self.schema)
        self.env.reset_db()

    def _table_info(self, table):
        names = ('column', 'type', 'notnull', 'default', 'pk')
        with self.env.db_query as db:
            cursor = db.cursor()
            cursor.execute("PRAGMA table_info(%s)" % db.quote(table))
            return [dict(zip(names, row[1:6])) for row in cursor]

    def _index_info(self, table):
        with self.env.db_query as db:
            cursor = db.cursor()
            cursor.execute("PRAGMA index_list(%s)" % db.quote(table))
            results = {row[1]: {'unique': row[2]} for row in cursor}
            for index, info in results.items():
                cursor.execute("PRAGMA index_info(%s)" % db.quote(index))
                info['columns'] = [row[2] for row in cursor]
        return results

    def _drop_column(self, table, column):
        with self.env.db_transaction as db:
            db.drop_column(table, column)

    def _query(self, stmt, *args):
        return self.env.db_query(stmt, args)

    def test_remove_simple_keys(self):
        coldef = {
            'id':       {'column': 'id', 'type': self.DATATYPE_INTEGER,
                         'notnull': 0, 'default': None, 'pk': 1},
            'username': {'column': 'username', 'type': self.DATATYPE_TEXT,
                         'notnull': 0, 'default': None, 'pk': 0},
            'email':    {'column': 'email', 'type': self.DATATYPE_TEXT,
                         'notnull': 0, 'default': None, 'pk': 0},
            'enabled':  {'column': 'enabled', 'type': self.DATATYPE_INTEGER,
                         'notnull': 0, 'default': None, 'pk': 0},
            'extra':    {'column': 'extra', 'type': self.DATATYPE_TEXT,
                         'notnull': 0, 'default': None, 'pk': 0},
        }
        columns_0 = self._table_info('test_simple')
        self.assertEqual([coldef['id'], coldef['username'], coldef['email'],
                          coldef['enabled'], coldef['extra']], columns_0)
        indices_0 = self._index_info('test_simple')
        self.assertEqual(['test_simple_email_idx', 'test_simple_username_idx'],
                         sorted(indices_0))

        self._drop_column('test_simple', 'extra')
        columns_1 = self._table_info('test_simple')
        indices_1 = self._index_info('test_simple')
        self.assertEqual([coldef['id'], coldef['username'], coldef['email'],
                          coldef['enabled']], columns_1)
        self.assertEqual(indices_1, indices_0)

        self._drop_column('test_simple', 'id')
        columns_2 = self._table_info('test_simple')
        indices_2 = self._index_info('test_simple')
        self.assertEqual([coldef['username'], coldef['email'],
                          coldef['enabled']], columns_2)
        self.assertEqual(indices_2, indices_0)

        self._drop_column('test_simple', 'username')
        columns_3 = self._table_info('test_simple')
        indices_3 = self._index_info('test_simple')
        self.assertEqual([coldef['email'], coldef['enabled']], columns_3)
        self.assertEqual(['test_simple_email_idx'], sorted(indices_3))

        self._drop_column('test_simple', 'email')
        columns_4 = self._table_info('test_simple')
        indices_4 = self._index_info('test_simple')
        self.assertEqual([coldef['enabled']], columns_4)
        self.assertEqual({}, indices_4)

    def test_remove_composite_keys(self):
        indices_0 = self._index_info('test_composite')
        self.assertEqual(['sqlite_autoindex_test_composite_1',
                          'test_composite_name_enabled_idx',
                          'test_composite_name_value_idx'],
                         sorted(indices_0))
        self.assertEqual({'unique': 1, 'columns': ['id', 'name']},
                         indices_0['sqlite_autoindex_test_composite_1'])
        self.assertEqual({'unique': 0, 'columns': ['name', 'value']},
                         indices_0['test_composite_name_value_idx'])
        self.assertEqual({'unique': 1, 'columns': ['name', 'enabled']},
                         indices_0['test_composite_name_enabled_idx'])

        self._drop_column('test_composite', 'id')
        indices_1 = self._index_info('test_composite')
        self.assertEqual(['test_composite_name_enabled_idx',
                          'test_composite_name_value_idx'],
                         sorted(indices_1))
        self.assertEqual(indices_0['test_composite_name_value_idx'],
                         indices_1['test_composite_name_value_idx'])
        self.assertEqual(indices_0['test_composite_name_enabled_idx'],
                         indices_1['test_composite_name_enabled_idx'])
        rows = self._query("""SELECT * FROM test_composite
                              ORDER BY name, value, enabled""")
        self.assertEqual([('bar', '42', 1), ('bar', '43', 0),
                          ('foo', '42', 1), ('foo', '43', 0)], rows)

        self._drop_column('test_composite', 'name')
        self.assertEqual({}, self._index_info('test_composite'))
        rows = self._query("""SELECT * FROM test_composite
                              ORDER BY value, enabled""")
        self.assertEqual([('42', 1), ('42', 1), ('43', 0), ('43', 0)], rows)


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(DatabaseFileTestCase))
    suite.addTest(makeSuite(SQLiteAdminTestCase))
    if get_dburi().startswith('sqlite:'):
        suite.addTest(makeSuite(SQLiteConnectionTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
