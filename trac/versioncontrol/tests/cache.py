# -*- coding: utf-8 -*-
#
# Copyright (C) 2005-2026 Edgewall Software
# Copyright (C) 2005 Christopher Lenz <cmlenz@gmx.de>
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
#
# Author: Christopher Lenz <cmlenz@gmx.de>

from datetime import datetime, timedelta
from unittest.mock import patch

from trac.db.util import IterableCursor
from trac.test import EnvironmentStub, Mock, makeSuite
from trac.util.datefmt import to_utimestamp, utc
from trac.versioncontrol import Repository, Changeset, Node, NoSuchChangeset
from trac.versioncontrol.cache import CachedRepository

import unittest


class CacheTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        self.log = self.env.log
        self.env.db_transaction.executemany(
            "INSERT INTO repository (id, name, value) VALUES (%s, %s, %s)",
            [(1, 'name', 'test-repos'),
             (1, 'youngest_rev', '')])

    def tearDown(self):
        self.env.reset_db()

    # Helpers

    def get_repos(self, get_changeset=None, youngest_rev=1):
        if get_changeset is None:
            def no_changeset(rev):
                raise NoSuchChangeset(rev)
            get_changeset = no_changeset
        return Mock(Repository, 'test-repos', {'name': 'test-repos', 'id': 1},
                    self.log,
                    get_changeset=get_changeset,
                    get_oldest_rev=lambda: 0,
                    get_youngest_rev=lambda: youngest_rev,
                    normalize_rev=lambda x: get_changeset(x).rev,
                    next_rev=(lambda x: int(x) < youngest_rev and x + 1
                                        or None))

    def preset_cache(self, *args):
        """Each arg is a (rev tuple, changes list of tuples) pair."""
        with self.env.db_transaction as db:
            for rev, changes in args:
                db("""INSERT INTO revision (repos, rev, time, author, message)
                      VALUES (1,%s,%s,%s,%s)
                      """, rev)
                if changes:
                    db.executemany("""
                          INSERT INTO node_change (repos, rev, path, node_type,
                                                   change_type, base_path,
                                                   base_rev)
                          VALUES (1, %s, %s, %s, %s, %s, %s)
                          """, [(rev[0],) + change for change in changes])
            db("""UPDATE repository SET value=%s
                  WHERE id=1 AND name='youngest_rev'
                  """, (args[-1][0][0],))

    # Tests

    def test_repr(self):
        repos = self.get_repos()
        cache = CachedRepository(self.env, repos, self.log)
        self.assertEqual("<CachedRepository 1 'test-repos' '/'>",
                         repr(cache))

    def test_initial_sync_with_empty_repos(self):
        repos = self.get_repos()
        cache = CachedRepository(self.env, repos, self.log)
        cache.sync()

        with self.env.db_query as db:
            self.assertEqual([], db(
                "SELECT rev, time, author, message FROM revision"))
            self.assertEqual(0, db("SELECT COUNT(*) FROM node_change")[0][0])

    def test_initial_sync(self):
        t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
        t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
        repos = self.get_repos(get_changeset=lambda x: changesets[int(x)],
                               youngest_rev=1)
        changes = [('trunk', Node.DIRECTORY, Changeset.ADD, None, None),
                   ('trunk/README', Node.FILE, Changeset.ADD, None, None)]
        changesets = [Mock(Changeset, repos, 0, '', '', t1,
                           get_changes=lambda: []),
                      Mock(Changeset, repos, 1, 'Import', 'joe', t2,
                           get_changes=lambda: iter(changes))]
        cache = CachedRepository(self.env, repos, self.log)
        cache.sync()

        with self.env.db_query as db:
            rows = db("SELECT rev, time, author, message FROM revision")
            self.assertEqual(len(rows), 2)
            self.assertEqual(('0', to_utimestamp(t1), '', ''), rows[0])
            self.assertEqual(('1', to_utimestamp(t2), 'joe', 'Import'),
                             rows[1])
            rows = db("""
                SELECT rev, path, node_type, change_type, base_path, base_rev
                FROM node_change""")
            self.assertEqual(len(rows), 2)
            self.assertEqual(('1', 'trunk', 'D', 'A', None, None), rows[0])
            self.assertEqual(('1', 'trunk/README', 'F', 'A', None, None),
                             rows[1])

    def test_insert_many_node_changes(self):
        when = datetime(2025, 2, 3, tzinfo=utc)
        repos = self.get_repos()
        cache = CachedRepository(self.env, repos, self.log)
        for rev, count in enumerate((0, 1, 127, 128, 129, 256, 257)):
            changes = [('src/文書%03d.txt' % i, Node.FILE, Changeset.COPY,
                        'old/%d.txt' % i, 0) for i in range(count)]
            cset = Mock(Changeset, repos, rev, 'many', 'joe', when,
                        get_changes=lambda: iter(changes))
            cache.insert_changeset(rev, cset)
            rows = self.env.db_query("""
                SELECT path,node_type,change_type,base_path,base_rev
                FROM node_change WHERE repos=1 AND rev=%s ORDER BY path
                """, (str(rev),))
            self.assertEqual([(path, 'F', 'C', base, '0')
                              for path, _, _, base, _ in changes], rows)

    def test_failed_node_iterator_rolls_back_all_batches(self):
        def changes():
            for i in range(300):
                yield 'src/file%d' % i, Node.FILE, Changeset.ADD, None, None
            raise RuntimeError('repository read failed')

        repos = self.get_repos()
        cset = Mock(Changeset, repos, 1, 'many', 'joe',
                    datetime(2025, 2, 3, tzinfo=utc), get_changes=changes)
        cache = CachedRepository(self.env, repos, self.log)
        with self.assertRaises(RuntimeError):
            cache.insert_changeset(1, cset)
        for table in ('revision', 'node_change'):
            self.assertEqual([], self.env.db_query(
                "SELECT rev FROM %s WHERE repos=1" % table))

    def test_duplicate_revision_preserves_existing_changes(self):
        repos = self.get_repos()
        cache = CachedRepository(self.env, repos, self.log)
        when = datetime(2025, 2, 3, tzinfo=utc)
        initial = [('src/original', Node.FILE, Changeset.ADD, None, None)]
        first = Mock(Changeset, repos, 1, 'original', 'joe', when,
                     get_changes=lambda: iter(initial))
        second = Mock(Changeset, repos, 1, 'duplicate', 'amy', when,
                      get_changes=lambda: self.fail('read duplicate changes'))
        cache.insert_changeset(1, first)
        with self.assertRaises(self.env.db_exc.IntegrityError):
            cache.insert_changeset(1, second)
        self.assertEqual([('original', 'joe')], self.env.db_query(
            "SELECT message,author FROM revision WHERE repos=1"))
        self.assertEqual([('src/original',)], self.env.db_query(
            "SELECT path FROM node_change WHERE repos=1"))

    def test_update_sync(self):
        t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
        t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
        t3 = datetime(2003, 1, 1, 1, 1, 1, 0, utc)
        self.preset_cache(
            (('0', to_utimestamp(t1), '', ''), []),
            (('1', to_utimestamp(t2), 'joe', 'Import'),
             [('trunk', 'D', 'A', None, None),
              ('trunk/README', 'F', 'A', None, None)]),
            )
        repos = self.get_repos(get_changeset=lambda x: changesets[int(x)],
                               youngest_rev=2)
        changes = [('trunk/README', Node.FILE, Changeset.EDIT, 'trunk/README',
                    1)]
        changesets = [
            None,
            Mock(Changeset, repos, 1, '', '', t2, get_changes=lambda: []),
            Mock(Changeset, repos, 2, 'Update', 'joe', t3,
                 get_changes=lambda: iter(changes))
            ]
        cache = CachedRepository(self.env, repos, self.log)
        cache.sync()

        with self.env.db_query as db:
            self.assertEqual([(to_utimestamp(t3), 'joe', 'Update')],
                db("SELECT time, author, message FROM revision WHERE rev='2'"))
            self.assertEqual([('trunk/README', 'F', 'E', 'trunk/README',
                               '1')],
                    db("""SELECT path, node_type, change_type, base_path,
                                 base_rev
                          FROM node_change WHERE rev='2'"""))

    def test_clean_sync(self):
        t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
        t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
        t3 = datetime(2003, 1, 1, 1, 1, 1, 0, utc)
        self.preset_cache(
            (('0', to_utimestamp(t1), '', ''), []),
            (('1', to_utimestamp(t2), 'joe', 'Import'),
             [('trunk', 'D', 'A', None, None),
              ('trunk/README', 'F', 'A', None, None)]),
            )
        repos = self.get_repos(get_changeset=lambda x: changesets[int(x)],
                               youngest_rev=2)
        changes1 = [('trunk', Node.DIRECTORY, Changeset.ADD, None, None),
                    ('trunk/README', Node.FILE, Changeset.ADD, None, None)]
        changes2 = [('trunk/README', Node.FILE, Changeset.EDIT, 'trunk/README',
                     1)]
        changesets = [
            Mock(Changeset, repos, 0, '**empty**', 'joe', t1,
                 get_changes=lambda: []),
            Mock(Changeset, repos, 1, 'Initial Import', 'joe', t2,
                 get_changes=lambda: iter(changes1)),
            Mock(Changeset, repos, 2, 'Update', 'joe', t3,
                 get_changes=lambda: iter(changes2))
            ]
        cache = CachedRepository(self.env, repos, self.log)
        cache.sync(clean=True)

        rows = self.env.db_query("""
            SELECT time, author, message FROM revision ORDER BY rev
            """)
        self.assertEqual(3, len(rows))
        self.assertEqual((to_utimestamp(t1), 'joe', '**empty**'), rows[0])
        self.assertEqual((to_utimestamp(t2), 'joe', 'Initial Import'),
                         rows[1])
        self.assertEqual((to_utimestamp(t3), 'joe', 'Update'), rows[2])

        rows = self.env.db_query("""
            SELECT rev, path, node_type, change_type, base_path, base_rev
            FROM node_change ORDER BY rev, path""")
        self.assertEqual(3, len(rows))
        self.assertEqual(('1', 'trunk', 'D', 'A', None, None), rows[0])
        self.assertEqual(('1', 'trunk/README', 'F', 'A', None, None), rows[1])
        self.assertEqual(('2', 'trunk/README', 'F', 'E', 'trunk/README', '1'),
                         rows[2])

    def test_sync_changeset(self):
        t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
        t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
        self.preset_cache(
            (('0', to_utimestamp(t1), '', ''), []),
            (('1', to_utimestamp(t2), 'joe', 'Import'),
             [('trunk', 'D', 'A', None, None),
              ('trunk/README', 'F', 'A', None, None)]),
            )
        repos = self.get_repos(get_changeset=lambda x: changesets[int(x)],
                               youngest_rev=1)
        changes1 = [('trunk', Node.DIRECTORY, Changeset.ADD, None, None),
                    ('trunk/README', Node.FILE, Changeset.ADD, None, None)]
        changesets = [
            Mock(Changeset, repos, 0, '**empty**', 'joe', t1,
                 get_changes=lambda: []),
            Mock(Changeset, repos, 1, 'Initial Import', 'joe', t2,
                 get_changes=lambda: iter(changes1)),
            ]
        cache = CachedRepository(self.env, repos, self.log)
        cache.sync_changeset(0)


        rows = self.env.db_query(
                "SELECT time, author, message FROM revision ORDER BY rev")
        self.assertEqual(2, len(rows))
        self.assertEqual((to_utimestamp(t1), 'joe', '**empty**'), rows[0])
        self.assertEqual((to_utimestamp(t2), 'joe', 'Import'), rows[1])

    def test_sync_changeset_if_not_exists(self):
        t = [
            datetime(2001, 1, 1, 1, 1, 1, 0, utc), # r0
            datetime(2002, 1, 1, 1, 1, 1, 0, utc), # r1
            datetime(2003, 1, 1, 1, 1, 1, 0, utc), # r2
            datetime(2004, 1, 1, 1, 1, 1, 0, utc), # r3
        ]
        self.preset_cache(
            (('0', to_utimestamp(t[0]), 'joe', '**empty**'), []),
            (('1', to_utimestamp(t[1]), 'joe', 'Import'),
             [('trunk', 'D', 'A', None, None),
              ('trunk/README', 'F', 'A', None, None)]),
            # not exists r2
            (('3', to_utimestamp(t[3]), 'joe', 'Add COPYING'),
             [('trunk/COPYING', 'F', 'A', None, None)]),
            )
        repos = self.get_repos(get_changeset=lambda x: changesets[int(x)],
                               youngest_rev=3)
        changes = [
            None,                                                       # r0
            [('trunk', Node.DIRECTORY, Changeset.ADD, None, None),      # r1
             ('trunk/README', Node.FILE, Changeset.ADD, None, None)],
            [('branches', Node.DIRECTORY, Changeset.ADD, None, None),   # r2
             ('tags', Node.DIRECTORY, Changeset.ADD, None, None)],
            [('trunk/COPYING', Node.FILE, Changeset.ADD, None, None)],  # r3
        ]
        changesets = [
            Mock(Changeset, repos, 0, '**empty**', 'joe', t[0],
                 get_changes=lambda: []),
            Mock(Changeset, repos, 1, 'Initial Import', 'joe', t[1],
                 get_changes=lambda: iter(changes[1])),
            Mock(Changeset, repos, 2, 'Created directories', 'john', t[2],
                 get_changes=lambda: iter(changes[2])),
            Mock(Changeset, repos, 3, 'Add COPYING', 'joe', t[3],
                 get_changes=lambda: iter(changes[3])),
            ]
        cache = CachedRepository(self.env, repos, self.log)
        self.assertRaises(NoSuchChangeset, cache.get_changeset, 2)
        cache.sync()
        self.assertRaises(NoSuchChangeset, cache.get_changeset, 2)

        self.assertIsNone(cache.sync_changeset(2))
        cset = cache.get_changeset(2)
        self.assertEqual('john', cset.author)
        self.assertEqual('Created directories', cset.message)
        self.assertEqual(t[2], cset.date)
        cset_changes = cset.get_changes()
        self.assertEqual(('branches', Node.DIRECTORY, Changeset.ADD, None,
                          None),
                         next(cset_changes))
        self.assertEqual(('tags', Node.DIRECTORY, Changeset.ADD, None, None),
                         next(cset_changes))
        self.assertRaises(StopIteration, next, cset_changes)

        rows = self.env.db_query(
                "SELECT time,author,message FROM revision ORDER BY rev")
        self.assertEqual(4, len(rows))
        self.assertEqual((to_utimestamp(t[0]), 'joe', '**empty**'), rows[0])
        self.assertEqual((to_utimestamp(t[1]), 'joe', 'Import'), rows[1])
        self.assertEqual((to_utimestamp(t[2]), 'john', 'Created directories'),
                         rows[2])
        self.assertEqual((to_utimestamp(t[3]), 'joe', 'Add COPYING'), rows[3])

    def test_sync_changeset_with_string_rev(self):  # ticket:11660

        class MockCachedRepository(CachedRepository):
            def db_rev(self, rev):
                return '%010d' % rev

        t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
        t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
        repos = self.get_repos(get_changeset=lambda x: changesets[int(x)],
                               youngest_rev=1)
        changesets = [
            Mock(Changeset, repos, 0, 'empty', 'joe', t1,
                 get_changes=lambda: []),
            Mock(Changeset, repos, 1, 'first', 'joe', t2,
                 get_changes=lambda: []),
            ]
        cache = MockCachedRepository(self.env, repos, self.log)

        cache.sync_changeset('0')   # not cached yet
        cache.sync_changeset('1')  # not cached yet
        rows = self.env.db_query(
            "SELECT rev,author FROM revision ORDER BY rev")
        self.assertEqual(2, len(rows))
        self.assertEqual(('0000000000', 'joe'), rows[0])
        self.assertEqual(('0000000001', 'joe'), rows[1])

        cache.sync_changeset('0')  # cached
        cache.sync_changeset('1')  # cached
        rows = self.env.db_query(
            "SELECT rev,author FROM revision ORDER BY rev")
        self.assertEqual(2, len(rows))
        self.assertEqual(('0000000000', 'joe'), rows[0])
        self.assertEqual(('0000000001', 'joe'), rows[1])

    def test_prefetch_timeline_revisions(self):
        from tracopt.versioncontrol.svn.svn_fs import SvnCachedRepository

        start = datetime(2025, 1, 1, tzinfo=utc)
        stop = start + timedelta(days=1)
        repos = self.get_repos()
        repos.normalize_rev = int
        cache = SvnCachedRepository(self.env, repos, self.log)
        self.env.db_transaction.executemany("""
            INSERT INTO revision (repos,rev,time,author,message)
            VALUES (%s,%s,%s,%s,%s)
            """, [(repo, cache.db_rev(i),
                   to_utimestamp(start if i < 258 else stop),
                   'author%d' % i, 'message%d-%d' % (repo, i))
                  for repo in (1, 2) for i in range(1, 259)])
        queries = []
        execute = IterableCursor.execute

        def count(cursor, sql, args=None):
            if 'FROM revision' in sql:
                queries.append(sql)
            return execute(cursor, sql, args)

        with patch.object(IterableCursor, 'execute', count):
            changesets = list(cache.get_changesets(start, stop))
        self.assertEqual(4, len(queries))
        self.assertEqual([(i, start, 'author%d' % i, 'message1-%d' % i)
                          for i in range(257, 0, -1)],
                         [(c.rev, c.date, c.author, c.message)
                          for c in changesets])
        self.assertEqual(cache.get_changeset(257).resource,
                         changesets[0].resource)

    def test_prefetch_browser_and_log_revisions(self):
        from trac.versioncontrol.api import EmptyChangeset
        from trac.versioncontrol.web_ui.util import get_changes
        from tracopt.versioncontrol.svn.svn_fs import SvnCachedRepository

        def normalize(rev):
            if rev == 'invalid':
                raise NoSuchChangeset(rev)
            return 257 if rev == 'head' else int(rev)

        repos = self.get_repos()
        repos.normalize_rev = normalize
        cache = SvnCachedRepository(self.env, repos, self.log)
        start = datetime(2025, 1, 1, tzinfo=utc)
        self.env.db_transaction.executemany("""
            INSERT INTO revision (repos,rev,time,author,message)
            VALUES (%s,%s,%s,%s,%s)
            """, [(repo, cache.db_rev(i), to_utimestamp(start),
                   'author%d' % i, 'message%d-%d' % (repo, i))
                  for repo in (1, 2) for i in range(258)])
        queries = []
        execute = IterableCursor.execute

        def count(cursor, sql, args=None):
            if 'FROM revision' in sql:
                queries.append(sql)
            return execute(cursor, sql, args)

        # Retain the original keys for aliases, collapse exact duplicates
        # and keep empty entries for missing or invalid revisions.
        revs = [257, 'head', '001', 'invalid', 258] + list(range(258))
        with patch.object(IterableCursor, 'execute', count), \
                patch.object(self.log, 'warning') as warning:
            changes = get_changes(cache, iter(revs + revs), self.log)
        self.assertEqual(3, len(queries))
        self.assertEqual(list(dict.fromkeys(revs)), list(changes))
        self.assertEqual(2, warning.call_count)
        for rev in ('invalid', 258):
            self.assertIsInstance(changes[rev], EmptyChangeset)
            self.assertEqual(rev, changes[rev].rev)
        for rev in ['head', '001'] + list(range(258)):
            change = changes[rev]
            n = normalize(rev)
            self.assertEqual((n, start, 'author%d' % n, 'message1-%d' % n),
                             (change.rev, change.date, change.author,
                              change.message))
        self.assertEqual(cache.get_changeset(1).resource,
                         changes['001'].resource)

    def test_prefetch_skips_revisions_removed_during_resync(self):
        from tracopt.versioncontrol.svn.svn_fs import SvnCachedRepository

        def normalize(rev):
            if int(rev) == 4:
                raise NoSuchChangeset(rev)
            return int(rev)

        start = datetime(2025, 1, 1, tzinfo=utc)
        repos = self.get_repos()
        repos.normalize_rev = normalize
        cache = SvnCachedRepository(self.env, repos, self.log)
        self.env.db_transaction.executemany("""
            INSERT INTO revision (repos,rev,time,author,message)
            VALUES (1,%s,%s,'joe','message')
            """, [(cache.db_rev(i), to_utimestamp(start))
                  for i in range(1, 133)])
        changesets = cache.get_changesets(start, start + timedelta(days=1))
        self.assertEqual(132, next(changesets).rev)
        # Simulate a concurrent resync before the second batch is retrieved.
        self.env.db_transaction("DELETE FROM revision WHERE repos=1 AND rev=%s",
                                (cache.db_rev(3),))
        self.assertEqual(list(range(131, 4, -1)) + [2, 1],
                         [c.rev for c in changesets])

    def test_prefetch_preserves_custom_changeset_lookup(self):
        from trac.versioncontrol.web_ui.util import get_changes
        from tracopt.versioncontrol.svn.svn_fs import SvnCachedRepository

        class CustomRepository(SvnCachedRepository):
            def get_changeset(self, rev):
                return 'custom:' + rev

        start = datetime(2025, 1, 1, tzinfo=utc)
        self.preset_cache((('0000000001', to_utimestamp(start), 'joe', ''), []))
        cache = CustomRepository(self.env, self.get_repos(), self.log)
        self.assertEqual(['custom:0000000001'],
                         list(cache.get_changesets(start, start + timedelta(1))))
        self.assertEqual({'1': 'custom:1', '01': 'custom:01'},
                         get_changes(cache, ['1', '01', '1']))

    def test_get_changes(self):
        t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
        t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
        self.preset_cache(
            (('0', to_utimestamp(t1), '', ''), []),
            (('1', to_utimestamp(t2), 'joe', 'Import'),
             [('trunk', 'D', 'A', None, None),
              ('trunk/RDME', 'F', 'A', None, None)]),
            )
        repos = self.get_repos()
        cache = CachedRepository(self.env, repos, self.log)
        self.assertEqual('1', cache.youngest_rev)
        changeset = cache.get_changeset(1)
        self.assertEqual('joe', changeset.author)
        self.assertEqual('Import', changeset.message)
        self.assertEqual(t2, changeset.date)
        changes = changeset.get_changes()
        self.assertEqual(('trunk', Node.DIRECTORY, Changeset.ADD, None, None),
                         next(changes))
        self.assertEqual(('trunk/RDME', Node.FILE, Changeset.ADD, None, None),
                         next(changes))
        self.assertRaises(StopIteration, next, changes)


def test_suite():
    return makeSuite(CacheTestCase)


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
