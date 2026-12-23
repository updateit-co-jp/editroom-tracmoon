#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Copyright (C) 2008-2026 Edgewall Software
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

import os
import re
import tempfile
import unittest

from trac.util import create_file, read_file
from trac.admin.tests.functional import AuthorizationTestCaseSetup
from trac.tests.contentgen import random_page, random_word, \
                                  random_unique_camel
from trac.tests.functional import FunctionalTestCaseSetup, has_svn, \
                                  b, internal_error, tc


class TestAdminRepositoryAuthorization(AuthorizationTestCaseSetup):
    def runTest(self):
        """Check permissions required to access the Version Control
        Repositories panel."""
        self.test_authorization('/admin/versioncontrol/repository',
                                'VERSIONCONTROL_ADMIN', "Manage Repositories")


class TestAdminInvalidRepository(FunctionalTestCaseSetup):
    def runTest(self):
        """Repository with an invalid path is rendered with an error
        message on the repository admin page.
        """
        if os.name == 'nt':
            repodir = r'C:\the\invalid\path'
            breakable = r'C:\{0}the\{0}invalid\{0}path'.format('\u200b')
        else:
            repodir = '/the/invalid/path'
            breakable = '/the/\u200binvalid/\u200bpath'
        self._tester.go_to_admin("Repositories")
        tc.formvalue('trac-addrepos', 'name', 'InvalidRepos')
        tc.formvalue('trac-addrepos', 'dir', repodir)
        tc.submit()
        tc.find('<span class="missing" title="[^"]*">%s</span>' %
                re.escape(breakable))


class TestExpandedDirectoryLink(FunctionalTestCaseSetup):
    def runTest(self):
        """Enter follows links added after keyboard navigation starts."""
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support.ui import WebDriverWait

        self._tester.go_to_front()
        driver = b.driver
        frame = driver.execute_script("""
            return document.body.appendChild(document.createElement('iframe'));
        """)
        self.addCleanup(driver.execute_script, 'arguments[0].remove()', frame)
        driver.switch_to.frame(frame)
        self.addCleanup(driver.switch_to.default_content)
        script = self._tester.url + '/chrome/common/js/keyboard_nav.js'
        link = driver.execute_async_script("""
            const [src, done] = arguments;
            const script = document.createElement('script');
            script.src = src;
            script.onerror = () => done(null);
            script.onload = () => {
                const link = document.createElement('a');
                link.href = 'about:blank#expanded-file';
                link.textContent = 'guide.txt';
                document.body.append(link);
                done(link);
            };
            document.head.append(script);
        """, script)
        self.assertIsNotNone(link)
        link.send_keys(Keys.ENTER)
        WebDriverWait(driver, 3).until(
            lambda d: d.execute_script('return location.hash') == '#expanded-file')


class TestEmptySvnRepo(FunctionalTestCaseSetup):
    def runTest(self):
        """Check empty repository"""
        browser_url = self._tester.url + '/browser'
        self._tester.go_to_url(browser_url)
        tc.notfind(r'<a[^>]*>\s*Last Change\s*</a>')
        tc.follow('Revision Log')
        tc.notfind('Error: Nonexistent path')


class TestRepoCreation(FunctionalTestCaseSetup):
    def runTest(self):
        """Create a directory tree in the repository"""
        # This should probably use the svn bindings...
        directories = []
        for component in ('component1', 'component2'):
            directories.append(component)
            for subdir in ('branches', 'tags', 'trunk'):
                directories.append('/'.join([component, subdir]))
        commit_message = 'Create component trees.'
        self._testenv.svn_mkdir(directories, commit_message)

        browser_url = self._tester.url + '/browser'
        self._tester.go_to_url(browser_url)
        tc.find('component1')
        tc.find('component2')
        tc.follow('Last Change')
        tc.url(self._tester.url + '/changeset/1/', regexp=False)
        tc.find(commit_message)
        for directory in directories:
            tc.find(directory)
        tc.back()
        tc.follow('Revision Log')
        # (Note that our commit log message is short enough to avoid
        # truncation.)
        tc.find(commit_message)
        tc.follow('Timeline')
        # (Note that our commit log message is short enough to avoid
        # truncation.)
        tc.find(commit_message)
        tc.formvalue('prefs', 'ticket', False)
        tc.formvalue('prefs', 'milestone', False)
        tc.formvalue('prefs', 'wiki', False)
        tc.submit(formname='prefs')
        tc.find('by.*admin')
        # (Note that our commit log message is short enough to avoid
        # truncation.)
        tc.find(commit_message)


class TestRepoBrowse(FunctionalTestCaseSetup):
    # TODO: move this out to a subversion-specific testing module
    def runTest(self):
        """Add a file to the repository and verify it is in the browser"""
        # Add a file to Subversion
        tempfilename = random_word() + '_repo_browse.txt'
        fulltempfilename = 'component1/trunk/' + tempfilename
        revision = self._testenv.svn_add(fulltempfilename, random_page())

        # Verify that it appears in the browser view:
        browser_url = self._tester.url + '/browser'
        self._tester.go_to_url(browser_url)
        tc.find('component1')
        tc.follow('component1')
        tc.follow('trunk')
        tc.follow(tempfilename)
        self._tester.quickjump('[%s]' % revision)
        tc.find('Changeset %s' % revision)
        tc.find('admin')
        tc.find('Add %s' % fulltempfilename)
        tc.find('1 added')
        tc.follow('Timeline')
        tc.find('Add %s' % fulltempfilename)

        self._check_blame_keyboard(fulltempfilename)

    def _check_blame_keyboard(self, filename):
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support.ui import WebDriverWait

        tc.go(self._tester.url + '/browser/' + filename + '?annotate=blame')
        driver = b.driver
        url = driver.current_url
        line = driver.find_element('css selector', '#L1 a')
        driver.execute_script('arguments[0].focus()', line)
        ActionChains(driver).key_down(Keys.SHIFT).send_keys(Keys.TAB) \
            .key_up(Keys.SHIFT).perform()
        trigger = driver.switch_to.active_element
        self.assertEqual(driver.find_element(
            'css selector', '#preview tbody th.blame button'), trigger)
        trigger.send_keys(Keys.ENTER)
        wait = WebDriverWait(driver, 5)
        close = wait.until(lambda d: d.find_element(
            'css selector', 'body > .message .inlinebuttons input'))
        self.assertEqual(close, driver.switch_to.active_element)
        close.send_keys(Keys.ESCAPE)
        self.assertFalse(close.is_displayed())
        self.assertEqual(trigger, driver.switch_to.active_element)
        trigger.send_keys(Keys.SPACE)
        self.assertEqual(close, driver.switch_to.active_element)
        close.send_keys(Keys.ENTER)
        self.assertFalse(close.is_displayed())
        self.assertEqual(trigger, driver.switch_to.active_element)
        self.assertEqual(url, driver.current_url)


class TestNewFileLog(FunctionalTestCaseSetup):
    # TODO: move this out to a subversion-specific testing module
    def runTest(self):
        """Verify browser log for a new file"""
        tempfilename = random_word() + '_new.txt'
        fulltempfilename = 'component1/trunk/' + tempfilename
        revision = self._testenv.svn_add(fulltempfilename, '')
        tc.go(self._tester.url + '/log/' + fulltempfilename)
        tc.find('@%d' % revision)
        tc.find('Add %s' % fulltempfilename)


class RegressionTestTicket5819(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5819
        Events with identical dates are reversed in timeline
        """
        # Multiple events very close together
        files = ['a', 'b', 'c', 'd']
        for filename in files:
            # We do a mkdir because it's easy.
            self._testenv.svn_mkdir(['component1/trunk/' + filename],
                     'Create component1/%s' % filename)
        self._tester.go_to_timeline()
        # They are supposed to show up in d, c, b, a order.
        components = '.*'.join('Create component1/%s' % f
                               for f in reversed(files))
        tc.find(components, 's')


class RegressionTestTicket11186(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11186
        TracError should be raised when repository with name already exists
        """
        def add_repository(name):
            tc.formvalue('trac-addrepos', 'name', name)
            tc.formvalue('trac-addrepos', 'dir',
                         os.path.abspath('/var/svn/%s' % name))
            tc.submit()

        def go_to_repository_admin():
            self._tester.go_to_admin()
            tc.follow("\\bRepositories\\b")
            tc.url(self._tester.url + '/admin/versioncontrol/repository',
                   regexp=False)

        # TracError raised if repository already defined in database.
        go_to_repository_admin()
        name1 = random_word()
        add_repository(name1)
        tc.find(r'The repository "%s" has been added\.' % name1)
        add_repository(name1)
        tc.find(r'The repository &#34;%s&#34; already exists\.' % name1)
        tc.notfind(internal_error)

        # TracError raised if repository already defined in trac.ini.
        name2 = random_word().lower()
        env = self._testenv.get_trac_environment()
        env.config.set('repositories', '%s.dir' % name2,
                       os.path.abspath('/var/svn/%s' % name2))
        env.config.save()
        go_to_repository_admin()
        add_repository(name2)
        tc.find(r'The repository &#34;%s&#34; already exists\.' % name2)
        tc.notfind(internal_error)


class RegressionTestTicket11186Alias(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11186 alias
        TracError should be raised when repository alias with name already
        exists
        """
        self._tester.go_to_admin()
        tc.follow("\\bRepositories\\b")
        tc.url(self._tester.url + '/admin/versioncontrol/repository',
               regexp=False)
        word = random_word()
        target = '%s_repos' % word
        name = '%s_alias' % word
        tc.formvalue('trac-addrepos', 'name', target)
        tc.formvalue('trac-addrepos', 'dir',
                     os.path.abspath('/var/svn/%s' % target))
        tc.submit()
        # Jinja2 tc.find('The repository &#34;%s&#34; has been added.' % target)
        tc.find('The repository "%s" has been added.' % target)

        # Add alias.
        tc.formvalue('trac-addalias', 'name', name)
        tc.formvalue('trac-addalias', 'alias', target)
        tc.submit()
        # Jinja2 tc.find('The alias &#34;%s&#34; has been added.' % name)
        tc.find('The alias "%s" has been added.' % name)

        # sync_per_request checkbox should not be shown on detail page.
        tc.follow(name)
        tc.notfind('<input type="checkbox" name="sync_per_request" value="1"/>')

        # Adding same alias again will raise a TracError.
        tc.follow("\\bRepositories\\b")
        tc.formvalue('trac-addalias', 'name', name)
        tc.formvalue('trac-addalias', 'alias', target)
        tc.submit()
        tc.find('The alias &#34;%s&#34; already exists.' % name)
        tc.notfind(internal_error)


class RegressionTestRev5877(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of the source browser fix in r5877"""
        tc.go(self._tester.url + '/browser?range_min_secs=1')
        tc.notfind(internal_error)


class RegressionTestTicket11194(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11194
        TracError should be raised when repository with name already exists
        """
        self._tester.go_to_admin()
        tc.follow("\\bRepositories\\b")
        tc.url(self._tester.url + '/admin/versioncontrol/repository',
               regexp=False)

        word = random_word()
        names = ['%s_%d' % (word, n) for n in range(3)]
        tc.formvalue('trac-addrepos', 'name', names[0])
        tc.formvalue('trac-addrepos', 'dir',
                     os.path.abspath('/var/svn/%s' % names[0]))
        tc.submit()
        tc.notfind(internal_error)

        tc.formvalue('trac-addrepos', 'name', names[1])
        tc.formvalue('trac-addrepos', 'dir',
                     os.path.abspath('/var/svn/%s' % names[1]))
        tc.submit()
        tc.notfind(internal_error)

        tc.follow('\\b' + names[1] + '\\b')
        tc.url(self._tester.url + '/admin/versioncontrol/repository/' +
               names[1], regexp=False)
        tc.formvalue('edit', 'name', names[2])
        tc.submit('save')
        tc.notfind(internal_error)
        tc.url(self._tester.url + '/admin/versioncontrol/repository',
               regexp=False)

        tc.follow('\\b' + names[2] + '\\b')
        tc.url(self._tester.url + '/admin/versioncontrol/repository/' +
               names[2], regexp=False)
        tc.formvalue('edit', 'name', names[0])
        tc.submit('save')
        tc.find('The repository &#34;%s&#34; already exists.' % names[0])
        tc.notfind(internal_error)


class RegressionTestTicket11346(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11346
        fix for log: link with revision ranges included oldest wrongly
        showing HEAD revision
        """
        # create new 3 revisions
        self._testenv.svn_mkdir(['ticket11346'], '')
        for i in (1, 2):
            rev = self._testenv.svn_add('ticket11346/file%d.txt' % i, '')
        tc.go(self._tester.url + '/log?revs=1-2')
        tc.find('@1')
        tc.find('@2')
        tc.notfind('@3')
        tc.notfind('@%d' % rev)


class RegressionTestTicket11355(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11355
        Save with no changes should redirect back to the repository listing.
        """
        # Add a repository
        self._tester.go_to_admin("Repositories")
        name = random_unique_camel()
        dir = os.path.join(tempfile.gettempdir(), name.lower())
        tc.formvalue('trac-addrepos', 'name', name)
        tc.formvalue('trac-addrepos', 'dir', dir)
        tc.submit('add_repos')
        # Jinja2 tc.find('The repository &#34;%s&#34; has been added.' % name)
        tc.find('The repository "%s" has been added.' % name)

        # Save unmodified form and redirect back to listing page
        tc.follow(r"\b%s\b" % name)
        tc.url(self._tester.url + '/admin/versioncontrol/repository/' + name,
               regexp=False)
        tc.submit('save', formname='edit')
        tc.url(self._tester.url + '/admin/versioncontrol/repository',
               regexp=False)
        tc.find("Your changes have been saved.")

        # Warning is added when repository dir is not an absolute path
        tc.follow(r"\b%s\b" % name)
        tc.url(self._tester.url + '/admin/versioncontrol/repository/' + name,
               regexp=False)
        tc.formvalue('edit', 'dir', os.path.basename(dir))
        tc.submit('save')
        tc.url('%s/admin/versioncontrol/repository/%s' %
               (self._tester.url, name), regexp=False)
        tc.find('The repository directory must be an absolute path.')


class RegressionTestTicket11438(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11438
        fix for log: link with revision ranges included "head" keyword
        """
        rev = self._testenv.svn_mkdir(['ticket11438'], '')
        rev = self._testenv.svn_add('ticket11438/file1.txt', '')
        rev = self._testenv.svn_add('ticket11438/file2.txt', '')
        tc.go(self._tester.url + '/intertrac/log:@%d:head' % (rev - 1))
        tc.url('%s/log/?revs=%d-head' % (self._tester.url, rev - 1),
               regexp=False)
        tc.notfind('@%d' % (rev + 1))
        tc.find('@%d' % rev)
        tc.find('@%d' % (rev - 1))
        tc.notfind('@%d' % (rev - 2))


class RegressionTestTicket11584(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11584
        don't raise NoSuchChangeset for empty repository if no "rev" parameter
        """
        repo_path = self._testenv.svnadmin_create('repo-t11584')

        self._tester.go_to_admin()
        tc.follow("\\bRepositories\\b")
        tc.url(self._tester.url + '/admin/versioncontrol/repository',
               regexp=False)

        tc.formvalue('trac-addrepos', 'name', 't11584')
        tc.formvalue('trac-addrepos', 'dir', repo_path)
        tc.submit()
        tc.notfind(internal_error)
        self._testenv._tracadmin('repository', 'sync', 't11584')

        browser_url = self._tester.url + '/browser/t11584'
        self._tester.go_to_url(browser_url)
        tc.notfind('Error: No such changeset')


class RegressionTestTicket11618(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11618
        fix for malformed `readonly="True"` attribute in repository admin.
        """
        env = self._testenv.get_trac_environment()
        env.config.set('repositories', 't11618.dir',
                       self._testenv.repo_path_for_initenv())
        env.config.save()
        try:
            self._tester.go_to_admin()
            tc.follow(r'\bRepositories\b')
            tc.url(self._tester.url + '/admin/versioncontrol/repository',
                   regexp=False)
            tc.follow(r'\bt11618\b')
            tc.url(self._tester.url + '/admin/versioncontrol/repository/t11618',
                   regexp=False)
            tc.notfind(' readonly="True"')
            tc.find(' readonly="readonly"')
        finally:
            env.config.remove('repositories', 't11618.dir')
            env.config.save()


class RegressionTestTicket11777(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11777
        fix for raw revisions in search results.
        """
        self._testenv.svn_mkdir(['ticket11777'], '')
        rev = self._testenv.svn_add('ticket11777/file1.txt', 'data',
                                    'ticket-11777')
        tc.go(self._tester.url +
              '/search?q=ticket-11777&noquickjump=1&changeset=on')
        tc.notfind(r'>\[%010d\]: ' % rev)
        tc.find(r'>\[%d\]: ' % rev)
        tc.find(' href="/changeset/%d"' % rev)


class RegressionTestTicket13401(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/13401
        fix crash in apr pool when accessing non-existent file in repository
        browser.
        """
        self._tester.go_to_url(self._tester.url + '/browser/missing.txt')
        tc.find(r'No node missing.txt at revision\b')
        self._tester.go_to_url(self._tester.url + '/export/2/missing.txt')
        tc.find(r'No node missing.txt at revision 2\b')


class RegressionTestTicket13625(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/13625
        fix for rendering diff with use_chunked_encoding option disabled.
        """
        env = self._testenv.get_trac_environment()
        rev = self._testenv.svn_add('ticket13625.txt', 'New file\n')
        tc.go(self._tester.url + '/changeset/%d' % rev)

        # Patch headers use LF; the added line keeps its repository bytes.
        expected = b"""\
Index: /ticket13625.txt
===================================================================
--- /dev/null
+++ /ticket13625.txt\t(revision %(rev)d)
@@ -0,0 +1 @@
+New file%(eol)s""" % {b'rev': rev,
                       b'eol': os.linesep.encode('ascii')}

        def test_diff(**options):
            for option, value in options.items():
                env.config.set('trac', option, value)
            env.config.save()
            code, content = tc.download_link('Unified Diff')
            self.assertEqual(200, code)
            self.assertEqual(expected, content)

        saved = read_file(env.config.filename, 'rb')
        try:
            test_diff(use_chunked_encoding='enabled')
            test_diff(use_chunked_encoding='disabled')
        finally:
            create_file(env.config.filename, saved, 'wb')


def _load_browser_script(test, name):
    test._tester.go_to_front()
    script_url = test._tester.url + '/chrome/common/js/' + name
    loaded = b.driver.execute_async_script("""
        const script = document.createElement('script');
        const done = arguments[arguments.length - 1];
        script.src = arguments[0];
        script.onload = () => done(true);
        script.onerror = () => done(false);
        document.head.append(script);
    """, script_url)
    test.assertTrue(loaded)


class TestBlameWhileLoading(FunctionalTestCaseSetup):
    def runTest(self):
        """Only the selected revision can update the annotation panel."""
        _load_browser_script(self, 'blame.js')
        result = b.driver.execute_async_script("""
            const done = arguments[0];
            const requests = [];
            const original = window.fetch;
            const table = document.createElement('table');
            table.className = 'code';
            table.innerHTML = '<tbody>' + [1, 2, 1].map(rev =>
                `<tr><th class="blame r${rev}"><a href="/changeset/${rev}/file">`
                + `${rev}</a></th></tr>`).join('') + '</tbody>';
            document.body.append(table);
            const select = n => table.querySelectorAll('th')[n].click();
            const settle = () => new Promise(resolve => setTimeout(resolve, 0));
            const resolve = (n, text) => {
                // Unlike a real Response, this settles within microtasks.
                requests[n].resolve({ok: true,
                                     text: () => Promise.resolve(text)});
                return settle();
            };
            const reject = n => {
                requests[n].reject(new Error());
                return settle();
            };
            const state = () => [
                Array.from(document.querySelectorAll(
                    'body > .message > .embedded'))
                    .filter(Trac.isVisible).map(el => el.textContent).join(''),
                Array.from(table.rows,
                           row => row.classList.contains('hilite'))
            ];
            async function run() {
                // Deliver late replies even if cancellation was requested.
                window.fetch = () => new Promise((resolve, reject) => {
                    requests.push({resolve, reject});
                });
                enableBlame('/changeset/', '', '/file');
                select(0);
                select(1);
                await resolve(1, 'second');
                await resolve(0, 'first');
                const latest = state();
                select(0);
                select(0);
                await resolve(2, 'cancelled');
                const cancelled = state();
                select(0);
                await reject(3);
                const failed = state();
                select(0);
                await resolve(4, 'retry');
                const retry = state();
                document.querySelector(
                    'body > .message .inlinebuttons input').click();
                const closed = state();
                select(2);
                const reopened = state();
                select(1);
                select(0);
                select(1);
                await resolve(5, 'stale second');
                await reject(6);
                const waiting = state();
                await resolve(7, 'new second');
                return {latest, cancelled, failed, retry, closed, reopened,
                        waiting, current: state(), count: requests.length};
            }
            run().catch(String).then(result => {
                window.fetch = original;
                table.remove();
                document.querySelectorAll('body > .message')
                        .forEach(message => message.remove());
                done(result);
            });
        """)
        empty = ['', [False, False, False]]
        first = ['retry', [True, False, True]]
        self.assertEqual({'latest': ['second', [False, True, False]],
                          'cancelled': empty, 'failed': empty,
                          'retry': first, 'closed': empty,
                          'reopened': first, 'count': 8,
                          'waiting': ['', [False, True, False]],
                          'current': ['new second', [False, True, False]]},
                         result)


class TestBlamePaths(FunctionalTestCaseSetup):
    def runTest(self):
        """Request the selected repository and decode its file name once."""
        from trac.web.href import Href

        _load_browser_script(self, 'blame.js')
        for repo, href, expected in (
                ('demo', 'demo/C%23.txt', '/C#.txt'),
                ('demo', 'demo/C%2523.txt', '/C%23.txt'),
                ('', 'C%2B%2B/A%26B.txt', 'C++/A&B.txt'),
                ('日', '%E6%97%A5/old%3F.txt', '/old?.txt'),
                ('team/app#test', 'team/app%23test/file', '/file'),
                ('app%23test', 'app%2523test/file', '/file'),
                ('app?test', 'app%3Ftest/file', '/file'),
                ('demo', 'demo', '100%.txt'),
                ('', '', '100%.txt')):
            with self.subTest(repo=repo, href=href):
                request = b.driver.execute_script("""
                    const [repo, href] = arguments;
                    const original = window.fetch;
                    const table = document.createElement('table');
                    table.className = 'code';
                    table.innerHTML = '<tbody><tr><th class="blame r1">'
                        + '<a>1</a></th></tr></tbody>';
                    document.body.append(table);
                    try {
                        table.querySelector('a').setAttribute('href',
                            '/changeset/1' + (href ? '/' + href : ''));
                        let request;
                        window.fetch = url => {
                            const [path, query] = url.split('?');
                            request = [path, new URLSearchParams(query)
                                             .get('annotate')];
                            return Promise.reject(new Error());
                        };
                        enableBlame('/changeset/', repo, '100%.txt');
                        table.querySelector('th').click();
                        return request;
                    } finally {
                        window.fetch = original;
                        table.remove();
                    }
                """, repo, href)
                self.assertEqual([Href('').changeset(1, repo), expected],
                                 request)


class TestDirectoryExpandWhileLoading(FunctionalTestCaseSetup):
    def runTest(self):
        """Folding a pending directory keeps its late rows hidden."""
        _load_browser_script(self, 'expand_dir.js')
        states = b.driver.execute_async_script("""
            const done = arguments[0];
            const requests = [];
            const original = window.fetch;
            const table = document.createElement('table');
            const body = table.createTBody();
            document.body.append(table);
            const addRow = name => {
                const row = body.insertRow();
                row.innerHTML = '<td class="name"><a class="dir" href="/browser/'
                    + name + '">' + name + '</a></td>';
                enableExpandDir(null, [row], {});
                return row;
            };
            const toggle = row =>
                toggleDir(row.querySelector('.expander'), {}, []);
            const settle = () => new Promise(resolve => setTimeout(resolve, 0));
            const reply = (n, html) => {
                // Unlike a real Response, this settles within microtasks.
                requests[n].resolve({ok: true,
                                     text: () => Promise.resolve(html)});
                return settle();
            };
            async function run() {
                window.fetch = () => new Promise((resolve, reject) => {
                    requests.push({resolve, reject});
                });
                const states = [];
                const row = addRow('folder');
                toggle(row);
                states.push(Trac.isVisible(row.nextElementSibling));
                toggle(row);
                states.push(Trac.isVisible(row.nextElementSibling));
                await reply(0,
                    '<tr class="loaded-child"><td class="name">child</td></tr>');
                const child = table.querySelector('.loaded-child');
                states.push(Trac.isVisible(child));
                toggle(row);
                states.push(Trac.isVisible(child), requests.length);

                const second = addRow('other');
                toggle(second);
                toggle(second);
                requests[1].reject(new Error());
                await settle();
                toggle(second);
                states.push(requests.length);
                await reply(2, '  ');
                states.push(second.nextElementSibling.textContent
                                  .includes('(empty)'));
                toggle(second);
                states.push(Trac.isVisible(second.nextElementSibling));
                const third = addRow('bad');
                toggle(third);
                await reply(3, '[unexpected proxy response');
                states.push(
                    third.nextElementSibling.classList.contains('error'),
                    !third.nextElementSibling.querySelector('.loading'));
                toggle(third);
                toggle(third);
                await reply(4, '<tr class="retried"><td>ok</td></tr>');
                states.push(
                    third.nextElementSibling.classList.contains('retried'));
                return states;
            }
            run().catch(String).then(states => {
                window.fetch = original;
                table.remove();
                done(states);
            });
        """)
        self.assertEqual([True, False, False, True, 1, 3, True, False,
                          True, True, True],
                         states)


class TestDirectoryExpandFromFragment(FunctionalTestCaseSetup):
    def runTest(self):
        """Restore encoded directory names, not similarly named siblings."""
        self._tester.go_to_front()
        script_url = self._tester.url + '/chrome/common/js/expand_dir.js'
        loaded = b.driver.execute_async_script("""
            const script = document.createElement('script');
            const done = arguments[arguments.length - 1];
            script.src = arguments[0];
            script.onload = () => done(true);
            script.onerror = () => done(false);
            document.head.append(script);
        """, script_url)
        self.assertTrue(loaded)
        for fragment, expected in (
                ('C%23', ['C%23']),
                ('C%2523', ['C%2523']),
                ('C%23/%E6%97%A5%2B', ['C%23', 'C%23/%E6%97%A5%2B']),
                ('C%23%2F%E6%97%A5%2B', []),
                ('C%23/%', [])):
            with self.subTest(fragment=fragment):
                state = b.driver.execute_async_script("""
                    const [fragment, done] = arguments;
                    const url = location.href, original = window.fetch;
                    const table = document.createElement('table');
                    table.innerHTML = '<tbody>'
                        + '<tr><td class="name"><a class="dir" href="C%23">'
                        + 'C#</a></td></tr>'
                        + '<tr><td class="name"><a class="dir" href="C%2523">'
                        + 'C%23</a></td></tr></tbody>';
                    document.body.append(table);
                    const rows = Array.from(table.rows), requests = [];
                    const base = new URL('.', location.href).pathname;
                    history.replaceState(history.state, '', '#' + fragment);
                    window.fetch = url => {
                        requests.push(url.pathname.slice(base.length));
                        return requests.length > 1 ? new Promise(() => {}) :
                            Promise.resolve(new Response(
                                '<tr><td class="name">'
                                + '<a class="dir" href="C%23/%E6%97%A5%2B">'
                                + '日+</a></td></tr>'));
                    };
                    enableExpandDir(null, rows, {});
                    setTimeout(() => {
                        history.replaceState(history.state, '', url);
                        window.fetch = original;
                        table.remove();
                        done([rows.filter(row => row.querySelector('.expander'))
                                  .length, requests]);
                    }, 50);
                """, fragment)
                self.assertEqual([2, expected], state)


def functionalSuite(suite=None):
    if not suite:
        import trac.tests.functional
        suite = trac.tests.functional.functionalSuite()
    suite.addTest(TestDirectoryExpandFromFragment())
    suite.addTest(TestDirectoryExpandWhileLoading())
    suite.addTest(TestBlameWhileLoading())
    suite.addTest(TestBlamePaths())
    if has_svn:
        suite.addTest(TestAdminRepositoryAuthorization())
        suite.addTest(RegressionTestTicket11355())
        suite.addTest(TestAdminInvalidRepository())
        suite.addTest(TestEmptySvnRepo())
        suite.addTest(TestRepoCreation())
        suite.addTest(TestRepoBrowse())
        suite.addTest(TestNewFileLog())
        suite.addTest(RegressionTestTicket5819())
        suite.addTest(RegressionTestTicket11186())
        suite.addTest(RegressionTestTicket11186Alias())
        suite.addTest(RegressionTestTicket11194())
        suite.addTest(RegressionTestTicket11346())
        suite.addTest(RegressionTestTicket11438())
        suite.addTest(RegressionTestTicket11584())
        suite.addTest(RegressionTestTicket11618())
        suite.addTest(RegressionTestTicket11777())
        suite.addTest(RegressionTestTicket13401())
        suite.addTest(RegressionTestTicket13625())
        suite.addTest(RegressionTestRev5877())
    else:
        print("SKIP: versioncontrol/tests/functional.py (no svn bindings)")

    suite.addTest(TestExpandedDirectoryLink())
    return suite


test_suite = functionalSuite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
