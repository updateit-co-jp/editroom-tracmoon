# -*- coding: utf-8 -*-
#
# Copyright (C) 2014-2026 Edgewall Software
# Copyright (c) 2026 update it, Inc.
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.
#
# This software consists of voluntary contributions made by many
# individuals. For the exact contribution history, see the revision
# history and logs, available at https://trac.edgewall.org/.

import io
import unittest
from unittest.mock import Mock, patch

from trac.core import TracError
from trac.resource import Resource
from trac.test import EnvironmentStub, MockRequest, makeSuite
from trac.versioncontrol.api import Changeset, Node, RepositoryManager
from trac.versioncontrol.web_ui.changeset import AnyDiffModule, ChangesetModule
from trac.web.api import RequestDone


class ChangesetModuleTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        self.cm = ChangesetModule(self.env)

    def test_default_repository_not_configured(self):
        """Test for regression of https://trac.edgewall.org/ticket/11599."""
        req = MockRequest(self.env, args={'new_path': '/'})
        self.assertRaises(TracError, self.cm.process_request, req)

    def test_properties_diff_view_modes(self):
        repos = Mock(reponame='', resource=Resource('repository', ''),
                     display_rev=str, short_rev=str, normalize_rev=int,
                     normalize_path=lambda path: path.lstrip('/'))

        def node(path, rev, text):
            return Mock(path=path, created_path=path, rev=rev, created_rev=rev,
                        content_type='text/plain',
                        resource=repos.resource.child('source', path, rev),
                        is_viewable=Mock(return_value=True),
                        get_properties=Mock(return_value={}),
                        get_content_length=Mock(return_value=len(text)),
                        get_content=Mock(side_effect=lambda: io.BytesIO(text)))

        def change(path, before=br'msg=\u524d\u63d0',
                   after=br'msg=\u5909\u66f4'):
            return (node(path, 1, before), node(path, 2, after),
                    Node.FILE, Changeset.EDIT)

        repos.get_changes.return_value = [
            change('messages_ja.properties'),
            change('messages.txt'),
            change('key.properties', br'review\u003dlabel=\u78ba\u8a8d',
                   br'review=label=\u78ba\u8a8d'),
        ]
        for mode in ('original', 'converted'):
            with self.subTest(mode=mode):
                req = MockRequest(self.env, args={
                    'new': '2', 'old': '1', 'new_path': '/',
                    'properties_unicode': mode,
                })
                with patch.object(RepositoryManager, 'get_repository_by_path',
                                  return_value=('', repos, '/')):
                    _, data = self.cm.process_request(req)
                self.assertTrue(data['has_properties_diffs'])
                properties, plain, key = data['changes']
                key_line = key['diffs'][0][0]['base']['lines'][0]
                self.assertIn(r'\u003d', key_line)
                if mode == 'converted':
                    self.assertIn('確認', key_line)
                properties_line = properties['diffs'][0][0]['base']['lines'][0]
                plain_line = plain['diffs'][0][0]['base']['lines'][0]
                if mode == 'converted':
                    self.assertEqual('msg=<del>前提</del>', properties_line)
                else:
                    self.assertEqual(plain_line, properties_line)
                self.assertIn(r'\u5', plain_line)

    def test_patch_download_zero_context_insertion_position(self):
        def node(rev, content):
            return Mock(path='notes.txt', created_path='notes.txt',
                        rev=rev, created_rev=rev, content_type='text/plain',
                        is_viewable=Mock(return_value=True),
                        get_content=Mock(return_value=io.BytesIO(content)))

        repos = Mock(reponame='', normalize_rev=int, normalize_path=str)
        repos.get_changes.return_value = [
            (node(1, b'alpha\nbravo\ncharlie\n'),
             node(2, b'alpha\ninserted\nbravo\ncharlie\n'),
             Node.FILE, Changeset.EDIT),
        ]
        req = MockRequest(self.env, args={'new': '2', 'old': '1',
                                          'new_path': '/', 'format': 'diff',
                                          'contextlines': '0'})
        with patch.object(RepositoryManager, 'get_repository_by_path',
                          return_value=('', repos, '/')):
            self.assertRaises(RequestDone, self.cm.process_request, req)

        patch_text = req.response_sent.getvalue()
        # Optional MIME parameters, line endings and explicit single-line
        # lengths do not change the insertion position.
        self.assertEqual('text/x-patch',
                         req.headers_sent['Content-Type'].split(';')[0])
        self.assertRegex(patch_text, rb'@@ -1,0 \+2(?:,1)? @@\r?\n'
                                     rb'\+inserted\r?\n')

    def test_search_labels_identify_named_repositories(self):
        names = ('', 'docs', 'source')
        repositories = []
        with self.env.db_transaction as db:
            for repo_id, name in enumerate(names, 1):
                db("INSERT INTO revision (repos, rev, time, author, message) "
                   "VALUES (%s, %s, %s, %s, %s)",
                   (repo_id, '42', 0, 'alice', 'Update docs'))
                repos = Mock(params={'id': repo_id}, reponame=name,
                             resource=Resource('repository', name))
                repos.normalize_rev.return_value = 42
                repos.display_rev.return_value = '42'
                repos.get_changeset_uid.return_value = (name, 42)
                repositories.append(repos)

        req = MockRequest(self.env)
        with patch.object(RepositoryManager, 'get_real_repositories',
                          return_value=repositories):
            results = {href: title for href, title, *_ in
                       self.cm.get_search_results(req, ['Update'],
                                                  ['changeset'])}
        self.assertEqual({
            req.href.changeset(42): '[42]: Update docs',
            req.href.changeset(42, 'docs'): '[42/docs]: Update docs',
            req.href.changeset(42, 'source'): '[42/source]: Update docs',
        }, results)


class AnyDiffModuleTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        self.mod = AnyDiffModule(self.env)

    def test_normal(self):
        req = MockRequest(self.env, path_info='/diff', args={'term': '/'})
        req.environ['HTTP_X_REQUESTED_WITH'] = 'XMLHttpRequest'
        self.assertTrue(self.mod.match_request(req))
        self.assertRaises(RequestDone, self.mod.process_request, req)
        self.assertEqual(b'[]', req.response_sent.getvalue())
        self.assertEqual('application/json;charset=utf-8',
                         req.headers_sent.get('Content-Type'))

    def test_without_term(self):
        req = MockRequest(self.env, path_info='/diff')
        req.environ['HTTP_X_REQUESTED_WITH'] = 'XMLHttpRequest'
        self.assertTrue(self.mod.match_request(req))
        self.assertRaises(RequestDone, self.mod.process_request, req)
        self.assertEqual(b'[]', req.response_sent.getvalue())
        self.assertEqual('application/json;charset=utf-8',
                         req.headers_sent.get('Content-Type'))


class ChangesetDownloadTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()

    def _get_patch(self, old, new, *, options=None, chunked=True,
                   viewable=True):
        def node(rev, content):
            return Mock(path='file.txt', rev=rev,
                        content_type='text/plain; charset=iso-8859-1',
                        is_viewable=Mock(return_value=viewable),
                        get_content=Mock(side_effect=lambda:
                                         io.BytesIO(content)))

        repos = Mock(reponame='', normalize_rev=int,
                     normalize_path=lambda path: path.lstrip('/'))
        repos.get_changes.return_value = [
            (node(1, old) if old is not None else None,
             node(2, new) if new is not None else None, Node.FILE,
             Changeset.ADD if old is None else
             Changeset.DELETE if new is None else Changeset.EDIT),
        ]
        self.env.config.set('trac', 'use_chunked_encoding',
                            'true' if chunked else 'false')
        req = MockRequest(self.env, path_info='/changeset/2',
                          args={'new': '2', 'old': '1', 'new_path': '/',
                                'format': 'diff'})
        for key, value in (options or {}).items():
            req.session['diff_' + key] = str(value)
        with patch.object(RepositoryManager, 'get_repository_by_path',
                          return_value=('', repos, '/')):
            self.assertRaises(RequestDone,
                              ChangesetModule(self.env).process_request, req)
        body = req.response_sent.getvalue()
        self.assertEqual('text/x-patch', req.headers_sent['Content-Type'])
        self.assertEqual(None if chunked else str(len(body)),
                         req.headers_sent.get('Content-Length'))
        return body

    def test_display_options_do_not_hide_patch_changes(self):
        old = b'one\n\nmatch\nBEFORE   value\nold\ntail\n'
        new = b'one\nmatch\nbefore value\nnew\ntail\n'
        unfiltered = self._get_patch(old, new)
        filtered = self._get_patch(old, new, options={
            'ignoreblanklines': 1, 'ignorecase': 1, 'ignorewhitespace': 1,
        })
        self.assertEqual(unfiltered, filtered)
        self.assertIn(b'@@ -1,6 +1,5 @@\n one\n-\n match\n', filtered)
        self.assertIn(b'-BEFORE   value\n-old\n+before value\n+new\n',
                      filtered)

    def test_final_newline_and_original_bytes(self):
        for chunked in (False, True):
            with self.subTest(chunked=chunked):
                old = b'prefix\r\ncaf\xe9'
                new = old + b'\r\n'
                self.assertIn(
                    b' prefix\r\n-caf\xe9\n'
                    b'\\ No newline at end of file\n+caf\xe9\r\n',
                    self._get_patch(old, new, chunked=chunked))
                self.assertIn(
                    b'-caf\xe9\r\n+caf\xe9\n'
                    b'\\ No newline at end of file\n',
                    self._get_patch(new, old, chunked=chunked))

    def test_nonempty_file_addition_and_deletion(self):
        remove = self._get_patch(b'one\n', None)
        self.assertIn(b'Index: file.txt\n', remove)
        self.assertIn(b'--- file.txt\t(revision 1)\n'
                      b'+++ /dev/null\n@@ -1 +0,0 @@\n-one\n', remove)
        add = self._get_patch(None, b'one\n')
        self.assertIn(b'Index: file.txt\n', add)
        self.assertIn(b'--- /dev/null\n+++ file.txt\t(revision 2)\n'
                      b'@@ -0,0 +1 @@\n+one\n', add)
        # Empty files have no text hunk in a plain unified diff.
        self.assertEqual(b'', self._get_patch(None, b''))
        self.assertEqual(b'', self._get_patch(b'', None))

    def test_unviewable_and_binary_files_are_omitted(self):
        self.assertEqual(b'', self._get_patch(b'one\n', b'two\n',
                                              viewable=False))
        self.assertEqual(b'', self._get_patch(b'one\0', b'two\0'))


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(ChangesetModuleTestCase))
    suite.addTest(makeSuite(ChangesetDownloadTestCase))
    suite.addTest(makeSuite(AnyDiffModuleTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
