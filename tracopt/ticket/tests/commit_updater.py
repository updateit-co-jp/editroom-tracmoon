# -*- coding: utf-8 -*-
#
# Copyright (C) 2013-2026 Edgewall Software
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
import textwrap
import unittest
from datetime import datetime
from unittest.mock import Mock as SpecMock, patch

from trac.perm import PermissionSystem
from trac.test import EnvironmentStub, Mock, MockRequest, makeSuite
from trac.ticket import Ticket
from trac.tests.contentgen import random_sentence
from trac.ticket.test import insert_ticket
from trac.util.datefmt import utc
from trac.versioncontrol.api import Repository, RepositoryManager
from trac.versioncontrol.web_ui.changeset import ChangesetModule
from trac.web.chrome import web_context
from trac.wiki.formatter import format_to_html
from trac.wiki.tests import formatter
from tracopt.ticket.commit_updater import CommitTicketUpdater
from tracopt.versioncontrol.svn.svn_fs import (
    SubversionRepository, SvnCachedRepository)


class CommitTicketUpdaterTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(enable=['trac.*',
                                           'tracopt.ticket.commit_updater.*'])
        self.env.config.set('ticket', 'commit_ticket_update_check_perms', False)
        self.repos = Mock(Repository, 'repos1', {'name': 'repos1', 'id': 1},
                          self.env.log, normalize_rev=lambda rev: 1)
        self.updater = CommitTicketUpdater(self.env)

    def tearDown(self):
        self.env.reset_db()

    def _make_tickets(self, num):
        self.tickets = []
        for i in range(num):
            ticket = insert_ticket(self.env, reporter='someone',
                                   summary=random_sentence())
            self.tickets.append(ticket)

    def test_changeset_added(self):
        self._make_tickets(1)
        message = 'This is the first comment. Refs #1.'
        chgset = Mock(repos=self.repos, rev=1, message=message, author='joe',
                      date=datetime(2001, 1, 1, 1, 1, 1, 0, utc))
        self.updater.changeset_added(self.repos, chgset)
        changes = self.tickets[0].get_change(cnum=1)
        self.assertEqual(textwrap.dedent("""\
            In [changeset:"1/repos1" 1/repos1]:
            {{{#!CommitTicketReference repository="repos1" revision="1"
            This is the first comment. Refs #1.
            }}}"""), changes['fields']['comment']['new'])

    def test_changeset_added_multiline_comment(self):
        self._make_tickets(1)
        message = ("This is a multiline comment.\n\n"
                   "It is multiline.\n\n"
                   "Refs #1.")
        chgset = Mock(repos=self.repos, rev=1, message=message, author='joe',
                      date=datetime(2001, 1, 1, 1, 1, 1, 0, utc))
        self.updater.changeset_added(self.repos, chgset)
        changes = self.tickets[0].get_change(cnum=1)
        self.assertEqual(textwrap.dedent("""\
            In [changeset:"1/repos1" 1/repos1]:
            {{{#!CommitTicketReference repository="repos1" revision="1"
            This is a multiline comment.

            It is multiline.

            Refs #1.
            }}}"""), changes['fields']['comment']['new'])

    def test_changeset_modified(self):
        self._make_tickets(2)
        message = 'This is the first comment. Refs #1.'
        old_chgset = Mock(repos=self.repos, rev=1,
                          message=message, author='joe',
                          date=datetime(2001, 1, 1, 1, 1, 1, 0, utc))
        message = 'This is the first comment after an edit. Refs #1, #2.'
        new_chgset = Mock(repos=self.repos, rev=1,
                          message=message, author='joe',
                          date=datetime(2001, 1, 2, 1, 1, 1, 0, utc))
        self.updater.changeset_added(self.repos, old_chgset)
        self.updater.changeset_modified(self.repos, new_chgset, old_chgset)
        changes = self.tickets[0].get_change(cnum=1)
        self.assertEqual(textwrap.dedent("""\
            In [changeset:"1/repos1" 1/repos1]:
            {{{#!CommitTicketReference repository="repos1" revision="1"
            This is the first comment. Refs #1.
            }}}"""), changes['fields']['comment']['new'])
        changes = self.tickets[1].get_change(cnum=1)
        self.assertEqual(textwrap.dedent("""\
            In [changeset:"1/repos1" 1/repos1]:
            {{{#!CommitTicketReference repository="repos1" revision="1"
            This is the first comment after an edit. Refs #1, #2.
            }}}"""), changes['fields']['comment']['new'])

    def test_commands_refs(self):
        commands ={(1,): 'Refs #1', (2,): 'refs #2',
                   (3,): 'refs ticket:3#comment:1',
                   (4,5): 'refs ticket:4#comment:description and '
                          'ticket:5#comment:1'}
        self._make_tickets(5)
        rev = 0

        for tkts, cmd in commands.items():
            rev += 1
            message = "This is the first comment. %s." % cmd
            chgset = Mock(repos=self.repos, rev=rev,
                          message=message, author='joe',
                          date=datetime(2001, 1, 1, 1, 1, 1, 0, utc))

            self.updater.changeset_added(self.repos, chgset)
            comment = self.updater.make_ticket_comment(self.repos, chgset)

            for tkt in tkts:
                change = self.tickets[tkt-1].get_change(cnum=1)
                self.assertEqual(comment, change['fields']['comment']['new'])


class SvnPrefixCommentTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(enable=['trac.*',
                                            'tracopt.ticket.commit_updater.*'])
        self.updater = CommitTicketUpdater(self.env)
        self.ticket = insert_ticket(self.env, summary='Example', status='new')
        self.second = insert_ticket(self.env, summary='Second', status='new')
        self.repos = self._repo()
        PermissionSystem(self.env).grant_permission('joe', 'TICKET_APPEND')

    def tearDown(self):
        self.env.reset_db()

    def _repo(self, cls=SvnCachedRepository, name='svn repo', uuid='svn-a'):
        repo = SpecMock(spec=cls)
        repo.reponame = name
        repo.get_base.return_value = uuid
        repo.get_changeset_uid.side_effect = lambda rev: (uuid, rev)
        repo.display_rev.side_effect = str
        return repo

    def _event(self, message, repo=None, rev=456, author='joe'):
        if repo is None:
            repo = self.repos
        change = Mock(repos=repo, rev=rev, message=message, author=author,
                      date=datetime(2026, 12, 14, tzinfo=utc),
                      is_viewable=lambda perm: True)
        repo.get_changeset.return_value = change
        return change

    def _enable(self):
        self.env.config.set('ticket', 'svn_commit_prefix_comment', True)

    def _comments(self, ticket=None):
        if ticket is None:
            ticket = self.ticket
        return [new for _, _, field, _, new, _ in ticket.get_changelog()
                if field == 'comment']

    def test_off_by_default_and_can_be_disabled(self):
        self.updater.changeset_added(self.repos, self._event('#1 First'))
        self.assertEqual([], self._comments())
        self._enable()
        self.updater.changeset_added(self.repos, self._event('#1: Second', rev=2))
        self.env.config.set('ticket', 'svn_commit_prefix_comment', False)
        self.updater.changeset_added(self.repos, self._event('#1 Third', rev=3))
        self.assertEqual(['[changeset:"2/svn repo" r2]'], self._comments())

    def test_post_commit_notification_adds_a_link_without_status_change(self):
        self._enable()
        self._event('#1：文書を直す\nRefs #2')
        manager = RepositoryManager(self.env)
        with patch.object(manager, 'get_repository',
                          return_value=self.repos), \
                patch.object(manager, 'get_real_repositories',
                             return_value=[self.repos]), \
                patch.object(self.updater, '_notify') as notify:
            self.assertEqual([], manager.notify('changeset_added', 'svn repo',
                                                [456]))
            self.repos.get_changeset.assert_called_with(456)
            self.assertEqual(2, notify.call_count)
        comment, = self._comments()
        self.assertEqual('[changeset:"456/svn repo" r456]', comment)
        self.assertIn('Refs #2', self._comments(self.second)[0])
        self.assertEqual('new', Ticket(self.env, self.ticket.id)['status'])
        with patch.object(manager, 'get_repository_by_path',
                          return_value=('svn repo', self.repos, '/')):
            ChangesetModule(self.env)
            context = web_context(MockRequest(self.env), self.ticket.resource)
            html = str(format_to_html(self.env, context, comment))
        self.assertIn('href="/trac.cgi/changeset/456/svn%20repo"', html)
        self.assertIn('>r456</a>', html)

    def test_non_prefix_git_and_modified_events(self):
        self._enable()
        for rev, message in enumerate(('Work #1', '\n#1: New line', '#1abc',
                                       '#1#comment:1', '#999 Fix', '#0 Nope',
                                       '#99999999999999999999 Nope'), 1):
            self.updater.changeset_added(self.repos, self._event(message, rev=rev))
        git = self._repo(Repository, 'git')
        self.updater.changeset_added(git, self._event('#1 Git', git, rev=100))
        self.updater.changeset_modified(
            self.repos, self._event('#1 Added in edit', rev=101), None)
        self.assertEqual([], self._comments())
        self.assertEqual([], self._comments(self.second))

    def test_append_permission_and_author_required(self):
        self._enable()
        self.env.config.set('ticket', 'commit_ticket_update_check_perms', False)
        for author in ('bob', None):
            event = self._event('#1 No permission', author=author)
            self.updater.changeset_added(self.repos, event)
        self.assertEqual([], self._comments())

    def test_existing_close_command_takes_precedence(self):
        self._enable()
        PermissionSystem(self.env).grant_permission('joe', 'TICKET_MODIFY')
        event = self._event('#1 文書を直す\nFixes #1')
        self.updater.changeset_added(self.repos, event)
        self.assertEqual([self.updater.make_ticket_comment(self.repos, event)],
                         self._comments())
        self.assertEqual('closed', Ticket(self.env, self.ticket.id)['status'])

    def test_retry_and_scoped_repositories_do_not_duplicate(self):
        self._enable()
        event = self._event('#1')
        self.updater.changeset_added(self.repos, event)
        # Simulate a new updater process with the same ticket database.
        self.updater._last_cset_id = None
        self.updater.changeset_added(self.repos, event)
        scope = self._repo(SubversionRepository, name='svn scope')
        self.updater.changeset_added(scope, self._event('#1', scope))
        another = self._repo(name='', uuid='svn-b')
        self.updater.changeset_added(another, self._event('#1', another))
        self.assertEqual(['[changeset:"456/svn repo" r456]',
                          '[changeset:"456" r456]'], self._comments())

    def test_batch_and_other_process_do_not_duplicate_across_scopes(self):
        self._enable()
        scope = self._repo(SubversionRepository, name='svn scope')
        # RepositoryManager.notify() walks the scopes first, then revisions.
        for repo in (self.repos, scope):
            for rev in (456, 457):
                self.updater.changeset_added(repo, self._event('#1', repo, rev))
        self.assertEqual(['[changeset:"456/svn repo" r456]',
                          '[changeset:"457/svn repo" r457]'],
                         self._comments())
        # A separate process knows only the database.
        other = CommitTicketUpdater(self.env)
        renamed = self._repo(SubversionRepository, name='renamed')
        other.changeset_added(renamed, self._event('#1', renamed, 456))
        self.assertEqual(2, len(self._comments()))


def macro_setup(tc):
    tc.env = EnvironmentStub(enable=('trac.*',
                                     'tracopt.ticket.commit_updater.*',))
    insert_ticket(tc.env, summary='the summary', status='new')
    def _get_repository(reponame):
        return Mock(get_changeset=_get_changeset, resource=None)
    def _get_changeset(rev=None):
        return Mock(message="the message. refs #1.  ", rev=rev)
    setattr(RepositoryManager(tc.env), 'get_repository', _get_repository)


MACRO_TICKET_TEST_CASES = """\
============================== No arguments
[[CommitTicketReference]]
------------------------------
<p>
</p><div class="message"><p>
the message. refs <a class="new ticket" href="/ticket/1" title="#1: the summary (new)">#1</a>.  <br />
</p>
</div><p>
</p>
------------------------------
"""


MACRO_NEWTICKET_TEST_CASES = """\
============================== No arguments
[[CommitTicketReference]]
------------------------------
<p>
<p class="hint">(The changeset message doesn't reference this ticket)</p>
</p>
------------------------------
"""


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(CommitTicketUpdaterTestCase))
    suite.addTest(makeSuite(SvnPrefixCommentTestCase))
    suite.addTest(formatter.test_suite(MACRO_TICKET_TEST_CASES,
                                       macro_setup, __file__,
                                       context=('ticket', 1)))
    suite.addTest(formatter.test_suite(MACRO_NEWTICKET_TEST_CASES,
                                       macro_setup, __file__,
                                       context=('ticket', None)))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
