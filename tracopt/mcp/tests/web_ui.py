# -*- coding: utf-8 -*-
#
# Copyright (c) 2026 update it, Inc. All rights reserved.
#
# This program and the accompanying materials are made available under the
# terms of the Modified BSD License which accompanies this distribution in
# COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.

from datetime import datetime, timedelta
import io
import json
import unittest
from unittest.mock import patch

from trac.core import Component, implements
from trac.perm import IPermissionPolicy, PermissionSystem
from trac.test import EnvironmentStub, MockRequest, makeSuite
from trac.ticket.test import insert_ticket
from trac.util.datefmt import utc
from trac.web.api import RequestDone
from trac.wiki.model import WikiPage
from trac.wiki.web_ui import WikiModule

from tracopt.mcp.service import ToolError, ToolService, json_bytes, tool_result
from tracopt.mcp.web_ui import TracMCPModule


class PrivateRows(Component):

    implements(IPermissionPolicy)

    def check_permission(self, action, username, resource, perm):
        if username != 'reader' or resource is None:
            return None
        if action == 'TICKET_VIEW':
            if resource.realm == 'ticket' and (resource.id == 2 or resource.version == 2):
                return False
            if resource.realm == 'comment' and resource.id == 3:
                return False
        if action == 'WIKI_VIEW' and resource.realm == 'wiki':
            if resource.id == 'PrivateWiki' or (
                    resource.id == 'PrivateRevision' and resource.version == 2):
                return False
        return None


class TracMCPTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(default_data=True, enable=[PrivateRows,
                                                               TracMCPModule,
                                                               WikiModule,
                                                               'trac.*'])
        self.env.config.set('trac', 'base_url', 'https://trac.example.invalid/projects/a')
        self.env.config.set('trac', 'permission_policies',
                            'PrivateRows, DefaultPermissionPolicy')
        permissions = PermissionSystem(self.env)
        for user in ('reader', 'maintainer'):
            permissions.grant_permission(user, 'TICKET_VIEW')
            permissions.grant_permission(user, 'WIKI_VIEW')
        self.module = TracMCPModule(self.env)
        self.clock = datetime(2026, 1, 1, tzinfo=utc)

    def tearDown(self):
        self.env.reset_db()

    def _req(self, message=None, *, raw=None, user='reader',
             remote_user='reader', headers=None, scheme='https', method='POST'):
        raw = raw if raw is not None else json.dumps(
            message, ensure_ascii=False).encode('utf-8')
        req = MockRequest(self.env, authname=user, remote_user=remote_user,
                          method=method, path_info='/mcp')
        req.environ.update({'wsgi.url_scheme': scheme, 'wsgi.input': io.BytesIO(raw),
                            'CONTENT_LENGTH': str(len(raw)),
                            'CONTENT_TYPE': 'application/json',
                            'HTTP_ACCEPT': 'application/json, text/event-stream'})
        req.environ.update(headers or {})
        return req

    def _send(self, message=None, **kw):
        req = self._req(message, **kw)
        with self.assertRaises(RequestDone):
            self.module.process_request(req)
        data = req.response_sent.getvalue()
        return int(req.status_sent[0].split()[0]), json.loads(data) if data else None

    def _call(self, tool, params, **kw):
        code, result = self._send(dict(jsonrpc='2.0', id=1, method='tools/call',
                                       params=dict(name=tool, arguments=params)),
                                  **kw)
        self.assertEqual(200, code)
        return result['result']

    def _ticket(self, text, **fields):
        return insert_ticket(self.env, summary=text, description=text,
                             status='new', **fields)

    def _wiki(self, name, text):
        page = WikiPage(self.env, name)
        page.text = text
        page.save('maintainer', '')
        return page

    def test_default_disabled_and_only_matches_exact_path(self):
        req = self._req()
        self.assertFalse(self.module.match_request(req))
        self.env.config.set('trac-mcp', 'enabled', 'true')
        self.assertTrue(self.module.match_request(req))
        req.environ['PATH_INFO'] = '/wiki/mcp'
        self.assertFalse(self.module.match_request(req))

    def test_handshake_catalog_and_stateless_transport(self):
        message = dict(jsonrpc='2.0', id=1, method='initialize',
                       params=dict(protocolVersion='2025-06-18', capabilities={},
                                   clientInfo={'name': 'test', 'version': '1'}))
        code, response = self._send(message)
        self.assertEqual(200, code)
        self.assertEqual('2025-06-18', response['result']['protocolVersion'])
        self.assertEqual((202, None), self._send(
            dict(jsonrpc='2.0', method='notifications/initialized')))
        _, catalog = self._send(dict(jsonrpc='2.0', id=2, method='tools/list'))
        tools = catalog['result']['tools']
        self.assertEqual({'trac_search', 'trac_get_ticket', 'trac_list_ticket_comments',
                          'trac_get_wiki_page'}, {t['name'] for t in tools})
        self.assertTrue(all(t['annotations']['readOnlyHint'] for t in tools))
        self.assertEqual(405, self._send(method='GET')[0])
        self.assertEqual(405, self._send(method='DELETE')[0])

    def test_authentication_origin_https_and_sql_logging(self):
        request = dict(jsonrpc='2.0', id=1, method='tools/list')
        self.assertEqual(401, self._send(request, remote_user=None)[0])
        self.assertEqual(401, self._send(request, remote_user='maintainer')[0])
        self.assertEqual(401, self._send(request, user='anonymous',
                                         remote_user='anonymous')[0])
        self.assertEqual(403, self._send(request, scheme='http')[0])
        self.assertEqual(403, self._send(request, headers={
            'HTTP_ORIGIN': 'https://cross-origin.example.invalid'})[0])
        self.assertEqual(200, self._send(request, headers={
            'HTTP_ORIGIN': 'https://trac.example.invalid'})[0])
        self.env.config.set('trac', 'base_url',
                            'https://trac.example.invalid:443/projects/a')
        self.assertEqual(200, self._send(request, headers={
            'HTTP_ORIGIN': 'https://trac.example.invalid'})[0])
        self.assertEqual(403, self._send(request, headers={
            'HTTP_ORIGIN': 'https://trac.example.invalid:8443'})[0])
        self.env.config.set('trac', 'base_url',
                            'https://trac.example.invalid/projects/a')
        self.env.config.set('trac', 'debug_sql', 'true')
        self.assertEqual(503, self._send(request)[0])

    def test_allow_insecure_http_is_an_explicit_opt_in(self):
        request = dict(jsonrpc='2.0', id=1, method='tools/list')
        remote = {'REMOTE_ADDR': '192.0.2.10'}
        self.env.config.set('trac', 'base_url',
                            'http://trac.example.invalid/projects/a')
        for allow, scheme, expected in (
                (False, 'http', 403),   # default: HTTPS is required
                (True, 'http', 200),    # opt-in on a plain-HTTP base_url
                (True, 'https', 403)):  # base_url and request must agree
            with self.subTest(allow=allow, scheme=scheme):
                self.env.config.set('trac-mcp', 'allow_insecure_http', allow)
                self.assertEqual(expected, self._send(
                    request, scheme=scheme, headers=remote)[0])
        # The opt-in does not make an https base_url accept plain HTTP.
        self.env.config.set('trac', 'base_url',
                            'https://trac.example.invalid/projects/a')
        self.assertEqual(403, self._send(request, scheme='http',
                                         headers=remote)[0])

    def test_invalid_base_url_port_returns_json_503(self):
        request = dict(jsonrpc='2.0', id=1, method='tools/list')
        for port in ('abc', '65536'):
            self.env.config.set('trac', 'base_url',
                                'https://trac.example.invalid:%s/projects/a'
                                % port)
            for headers in ({}, {'HTTP_ORIGIN': 'https://trac.example.invalid'}):
                with self.subTest(port=port, origin=headers):
                    status, response = self._send(request, headers=headers)
                    self.assertEqual(503, status)
                    self.assertEqual('MCP public URL is not configured.',
                                     response['error']['message'])

    def test_invalid_response_limit_does_not_exhaust_slots(self):
        request = dict(jsonrpc='2.0', id=7, method='tools/list')
        self.env.config.set('trac-mcp', 'max_concurrent_requests', '1')
        self.env.config.set('trac-mcp', 'max_response_bytes', '256 KiB')
        for _ in range(2):
            status, response = self._send(request)
            self.assertEqual(503, status)
            self.assertEqual(7, response['id'])
            self.assertEqual(-32000, response['error']['code'])
            self.assertNotIn('256 KiB', json.dumps(response))
        self.env.config.set('trac-mcp', 'max_response_bytes', '262144')
        status, response = self._send(request)
        self.assertEqual(200, status)
        self.assertIn('tools', response['result'])

    def test_invalid_mcp_limits_return_json_503(self):
        request = dict(jsonrpc='2.0', id=7, method='tools/call',
                       params=dict(name='trac_search', arguments={'query': 'Trac'}))
        for option in ('max_concurrent_requests', 'max_request_bytes',
                       'max_page_size', 'request_timeout'):
            with self.subTest(option=option):
                self.env.config.set('trac-mcp', option, 'invalid-limit')
                try:
                    status, response = self._send(request)
                finally:
                    self.env.config.remove('trac-mcp', option)
                self.assertEqual(503, status)
                self.assertEqual(None if option == 'max_request_bytes' else 7,
                                 response['id'])
                self.assertEqual(-32000, response['error']['code'])
                self.assertNotIn('invalid-limit', json.dumps(response))
        self.assertEqual(200, self._send(request)[0])

    def test_strict_input_and_transport_limits(self):
        self.assertEqual(400, self._send(raw=b'{"jsonrpc":"2.0","id":1,"id":2}')[0])
        self.assertEqual(400, self._send(raw=b'{"value":NaN}')[0])
        self.assertEqual(413, self._send(raw=b' ' * 32769)[0])
        self.assertEqual(411, self._send(raw=b'{}', headers={'CONTENT_LENGTH': ''})[0])
        self.assertEqual(415, self._send(raw=b'{}', headers={'CONTENT_TYPE': 'text/plain'})[0])
        self.assertEqual(400, self._send(raw=b'{}', headers={
            'QUERY_STRING': 'env=other'})[0])
        self.assertTrue(self._call('trac_get_ticket', {'ticket_id': True})['isError'])
        self.assertTrue(self._call('trac_get_wiki_page', {
            'name': 'WikiStart', 'env': 'other'})['isError'])
        with patch.object(self.module, '_slots', new=type('Busy', (), {
                'acquire': lambda self, **kw: False})()):
            self.assertEqual(429, self._send(
                dict(jsonrpc='2.0', id=1, method='tools/list'))[0])

    def test_integral_float_arguments_are_accepted_as_integers(self):
        ticket = self._ticket('abcdef')
        for i, text in enumerate(('first', 'second'), 1):
            ticket.save_changes('maintainer', text,
                                when=self.clock + timedelta(seconds=i))
        self._wiki('FloatPage', 'abcdef')

        result = self._call('trac_get_ticket', {
            'ticket_id': float(ticket.id), 'offset': 2.0})['structuredContent']
        self.assertIs(int, type(result['id']))
        self.assertEqual(ticket.id, result['id'])
        self.assertEqual('cdef', result['description']['text'])
        result = self._call('trac_get_wiki_page', {
            'name': 'FloatPage', 'offset': 3.0})['structuredContent']
        self.assertEqual('def', result['body']['text'])
        result = self._call('trac_search', {
            'query': 'abcdef', 'limit': 100.0})['structuredContent']
        self.assertEqual(2, len(result['items']))

        # A cursor stays valid when the same ID is sent in the other notation.
        # PrivateRows hides the second comment from "reader".
        user = dict(user='maintainer', remote_user='maintainer')
        for first_id, next_id in ((float(ticket.id), ticket.id),
                                  (ticket.id, float(ticket.id))):
            first = self._call('trac_list_ticket_comments', {
                'ticket_id': first_id, 'limit': 1.0}, **user)['structuredContent']
            self.assertEqual([1], [x['number'] for x in first['items']])
            rest = self._call('trac_list_ticket_comments', {
                'ticket_id': next_id, 'limit': 1.0,
                'cursor': first['next_cursor']}, **user)['structuredContent']
            self.assertEqual([2], [x['number'] for x in rest['items']])

    def test_numbers_outside_tool_arguments_do_not_break_requests(self):
        for value in ('0.5', '1e400', '1e9999999999999999999'):
            with self.subTest(value=value):
                raw = ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":'
                       '{"name":"trac_search","arguments":{"query":"word",'
                       '"limit":1e2},"_meta":{"value":%s}}}' % value).encode('utf-8')
                code, response = self._send(raw=raw)
                self.assertEqual(200, code)
                self.assertIn('structuredContent', response['result'])
                raw = b'{"jsonrpc":"2.0","id":%s,"method":"ping"}' % value.encode()
                self.assertEqual(400, self._send(raw=raw)[0])

    def test_integral_string_arguments_are_accepted_as_integers(self):
        ticket = self._ticket('abcdef')
        for suffix in ('', '.0', '.00'):
            with self.subTest(suffix=suffix):
                result = self._call('trac_get_ticket', {
                    'ticket_id': str(ticket.id) + suffix,
                    'offset': '2' + suffix})['structuredContent']
                self.assertIs(int, type(result['id']))
                self.assertEqual(ticket.id, result['id'])
                self.assertEqual('cdef', result['description']['text'])

    def test_non_integral_or_out_of_range_numbers_are_rejected(self):
        for value in ('1.5', '0.0', '101.0', '-1.0', '1e400', 'true', 'null',
                      # These would become integral or in range as float.
                      '1.00000000000000000001', '99.99999999999999999999',
                      '100.00000000000000000001', '0.99999999999999999999',
                      # Must be rejected without expanding the exponent.
                      '1e999999999', '1e-999999999', '1e9999999999999999999',
                      '1e-9999999999999999999',
                      '"1.5"', '"0"', '"101.0"', '"-1"', '"1e1"', '"1."',
                      '" 1"', '"1\\n"', '"1_0"', '"\uff11"', '""', '"abc"',
                      '"%s"' % ('9' * 5000)):
            with self.subTest(value=value):
                raw = ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":'
                       '{"name":"trac_search","arguments":'
                       '{"query":"word","limit":%s}}}' % value).encode('utf-8')
                code, response = self._send(raw=raw)
                self.assertEqual(200, code)
                self.assertTrue(response['result']['isError'])
                self.assertEqual('Invalid tool arguments.',
                                 response['result']['content'][0]['text'])

    def test_ticket_permissions_indistinguishable_from_missing(self):
        allowed = self._ticket('visible')
        private = self._ticket('only for maintainer')
        denied = self._call('trac_get_ticket', {'ticket_id': private.id})
        self.assertEqual(denied, self._call('trac_get_ticket', {'ticket_id': 9999}))
        for user, ticket in (('reader', allowed), ('maintainer', private)):
            result = self._call('trac_get_ticket', {'ticket_id': ticket.id},
                                user=user, remote_user=user)['structuredContent']
            self.assertEqual(ticket.id, result['id'])
            self.assertIn('/projects/a/ticket/', result['url'])

    def test_wiki_gates_current_revision_and_does_not_render_body(self):
        self._wiki('PrivateWiki', '秘匿 wiki')
        self._wiki('PrivateRevision', 'version one')
        self._wiki('PrivateRevision', 'secret version two')
        self._wiki('PublicWiki', '{{{#!html\n<b>literal</b>\n}}}')
        denied = self._call('trac_get_wiki_page', {'name': 'MissingWiki'})
        for name in ('PrivateWiki', 'PrivateRevision'):
            self.assertEqual(denied, self._call('trac_get_wiki_page', {'name': name}))
        page = self._call('trac_get_wiki_page', {'name': 'PublicWiki'})['structuredContent']
        self.assertIn('#!html', page['body']['text'])
        self.assertIn('version=1', page['url'])

    def test_search_paginates_visible_results_only_including_japanese(self):
        first = self._ticket('検索語 One', component='component1')
        self._ticket('検索語 hidden')
        last = self._ticket('検索語 Three')
        self._wiki('PrivateWiki', '検索語')
        self._wiki('PublicWiki', '検索語 visible')
        args = {'query': '検索語', 'limit': 1}
        page = self._call('trac_search', args)['structuredContent']
        self.assertEqual([first.id], [x['id'] for x in page['items']])
        token = page['next_cursor']
        self.assertTrue(token)
        page = self._call('trac_search', dict(args, cursor=token))['structuredContent']
        self.assertEqual([last.id], [x['id'] for x in page['items']])
        page = self._call('trac_search', dict(args, cursor=page['next_cursor']))['structuredContent']
        self.assertEqual(['PublicWiki'], [x['name'] for x in page['items']])
        self.assertIsNone(page['next_cursor'])
        self.assertTrue(self._call('trac_search', dict(args, query='other',
                                                      cursor=token))['isError'])
        filtered = self._call('trac_search', {'query': '検索語',
                                             'resource_type': 'ticket',
                                             'component': 'component1'})
        self.assertEqual([first.id], [x['id'] for x in filtered['structuredContent']['items']])

    def test_no_cursor_if_only_denied_rows_remain(self):
        self._ticket('同じ名前 visible')
        self._ticket('同じ名前 hidden')
        result = self._call('trac_search', {'query': '同じ名前', 'limit': 1})
        self.assertIsNone(result['structuredContent']['next_cursor'])

    def test_comments_have_real_numbers_and_hide_version_and_comment_acl(self):
        ticket = self._ticket('ticket')
        for i, text in enumerate(('first', 'version-hidden', 'comment-hidden',
                                  None, 'fifth'), 1):
            if text is None:
                ticket['summary'] = 'field-only'
            ticket.save_changes('maintainer', text,
                                when=self.clock + timedelta(seconds=i))
        args = {'ticket_id': ticket.id, 'limit': 1}
        first = self._call('trac_list_ticket_comments', args)['structuredContent']
        self.assertEqual(1, first['items'][0]['number'])
        self.assertTrue(first['items'][0]['url'].endswith('#comment:1'))
        rest = self._call('trac_list_ticket_comments',
                          dict(args, cursor=first['next_cursor']))['structuredContent']
        self.assertEqual(5, rest['items'][0]['number'])
        self.assertIsNone(rest['next_cursor'])
        all_comments = self._call('trac_list_ticket_comments', {'ticket_id': ticket.id},
                                  user='maintainer', remote_user='maintainer')
        self.assertEqual([1, 2, 3, 5], [x['number']
                         for x in all_comments['structuredContent']['items']])

    def test_comments_skip_empty_changes_before_lookahead(self):
        ticket = self._ticket('field changes')
        # Span more than one batch, including both forms of empty comment.
        # Whitespace is nonempty, even on databases with padded comparisons.
        comments = {1: 'first', 2: 'version-hidden', 3: 'comment-hidden',
                    71: '  '}
        for n in range(1, 73):
            ticket['summary'] = 'change %d' % n
            when = self.clock + timedelta(seconds=n)
            text = comments.get(n, '' if n % 2 else None)
            ticket.save_changes('maintainer', text, when=when)
        args = {'ticket_id': ticket.id, 'limit': 1}
        with patch.object(ToolService, '_rows', autospec=True,
                          side_effect=ToolService._rows) as rows:
            first = self._call('trac_list_ticket_comments',
                               args)['structuredContent']
            self.assertEqual([1], [c['number'] for c in first['items']])
            self.assertIsNotNone(first['next_cursor'])
            args['cursor'] = first['next_cursor']
            last = self._call('trac_list_ticket_comments',
                              args)['structuredContent']
            self.assertEqual([71], [c['number'] for c in last['items']])
            self.assertIsNone(last['next_cursor'])
        # One candidate query per page, plus two bodies and one lookahead.
        self.assertLessEqual(rows.call_count, 5)
        result = self._call('trac_get_ticket', {'ticket_id': ticket.id})
        self.assertEqual(when.isoformat(),
                         result['structuredContent']['fields']['changetime'])

    def test_hidden_comment_does_not_advance_exposed_update_time_or_search(self):
        ticket = self._ticket('visible date')
        t1 = self.clock + timedelta(seconds=1)
        t2 = self.clock + timedelta(seconds=2)
        ticket.save_changes('maintainer', 'visible comment', when=t1)
        ticket.save_changes('maintainer', 'hidden-secret-term', when=t2)
        result = self._call('trac_get_ticket', {'ticket_id': ticket.id})
        self.assertEqual(t1.isoformat(), result['structuredContent']['fields']['changetime'])
        self.assertEqual([], self._call('trac_search', {'query': 'hidden-secret-term'})
                         ['structuredContent']['items'])

    def test_visible_update_after_a_newer_change_is_deleted_between_batches(self):
        ticket = self._ticket('visible date')
        times = [self.clock + timedelta(seconds=n) for n in (1, 2, 3)]
        for when in times:
            ticket.save_changes('maintainer', 'comment', when=when)

        original_rows = ToolService._rows
        first_batch = True

        def rows(service, sql, args=()):
            nonlocal first_batch
            result = original_rows(service, sql, args)
            if first_batch:
                first_batch = False
                ticket.delete_change(cnum=3, when=times[-1] + timedelta(seconds=1))
            return result

        with patch('tracopt.mcp.service._BATCH_SIZE', 2), \
             patch.object(ToolService, '_rows', rows):
            result = self._call('trac_get_ticket', {'ticket_id': ticket.id})
        fields = result['structuredContent']['fields']
        self.assertEqual(times[0].isoformat(), fields['changetime'])

    def test_long_body_and_page_have_bounded_responses(self):
        ticket = self._ticket('日本語' * 7000)
        self.env.config.set('trac-mcp', 'max_response_bytes', '16384')
        first = self._call('trac_get_ticket', {'ticket_id': ticket.id})
        first_body = first['structuredContent']['description']
        self.assertTrue(first_body['truncated'])
        self.assertLess(len(json.dumps(first, ensure_ascii=False).encode()), 16384)
        second = self._call('trac_get_ticket',
                            {'ticket_id': ticket.id, 'offset': first_body['next_offset']})
        self.assertTrue(second['structuredContent']['description']['text'])

    def test_page_size_matches_full_json_at_byte_boundaries(self):
        service = ToolService(self.env, self._req(), 100, 1048576, 20)
        args = {'query': '日本語'}
        _, encode = service._cursor('search', args)
        keys = [[0, 9], [0, 1000], [1, 'Page'], [1, '資料' * 128]]
        rows = [(key, dict(title=key[1], excerpt='日本語💡"\\\n\t' * 20))
                for key in keys]
        # Reference the full wire encoding, including the prospective cursor
        # even for the last item. Leave the same space for the RPC wrapper.
        for n, key in enumerate(keys, 1):
            trial = dict(items=[row[1] for row in rows[:n]],
                         next_cursor=encode(key))
            cutoff = len(json_bytes(tool_result(trial))) + 512
            for delta in (-1, 0, 1):
                with self.subTest(count=n, delta=delta):
                    service.response_bytes = cutoff + delta
                    expected = n - 1 if delta < 0 else n
                    if not expected:
                        with self.assertRaisesRegex(ToolError, 'Item exceeds'):
                            service._page(args, rows, encode)
                        continue
                    page = service._page(args, rows, encode)
                    self.assertEqual([row[1] for row in rows[:expected]],
                                     page['items'])
                    self.assertEqual(encode(keys[expected - 1])
                                     if expected < len(rows) else None,
                                     page['next_cursor'])
                    self.assertEqual(expected, service.result_count)

    def test_page_size_does_not_reencode_previous_items(self):
        service = ToolService(self.env, self._req(), 100, 1048576, 20)
        rows = iter((n, dict(number=n)) for n in range(1, 103))
        with patch('tracopt.mcp.service.tool_result', wraps=tool_result) as wrap:
            page = service._page({}, rows, str)
        self.assertEqual(100, len(page['items']))
        self.assertEqual('100', page['next_cursor'])
        self.assertEqual(102, next(rows)[0])  # one visible item of lookahead
        # Bound work without relying on wall clock timings.
        self.assertLessEqual(sum(len(call.args[0]['items'])
                                 for call in wrap.call_args_list), 100)

    def test_comment_cursor_and_size_bounds_with_many_rows(self):
        ticket = self._ticket('large history')
        self.env.config.set('trac-mcp', 'max_response_bytes', '16384')
        for i in range(75):
            ticket.save_changes('maintainer', '日本語' * 1000,
                                when=self.clock + timedelta(seconds=i+1))
        args = {'ticket_id': ticket.id, 'limit': 100}
        result = self._call('trac_list_ticket_comments', args)
        self.assertLess(len(json.dumps(result, ensure_ascii=False).encode()), 16384)
        body = result['structuredContent']
        self.assertTrue(body['next_cursor'])
        self.assertTrue(body['items'][0]['body']['truncated'])
        following = self._call('trac_list_ticket_comments',
                               dict(args, cursor=body['next_cursor']))
        self.assertGreater(following['structuredContent']['items'][0]['number'],
                           body['items'][-1]['number'])
        self.assertTrue(self._call('trac_list_ticket_comments',
                                   dict(args, cursor=body['next_cursor']),
                                   user='maintainer', remote_user='maintainer')['isError'])

    def test_logs_do_not_contain_payloads(self):
        ticket = self._ticket('SECRET_BODY_123')
        self._call('trac_search', {'query': 'SECRET_KEYWORD_123'})
        self._call('trac_get_ticket', {'ticket_id': ticket.id})
        audit = ' '.join(message for _, message in self.env.log_messages)
        self.assertIn('tool=trac_get_ticket', audit)
        self.assertIn("user='reader'", audit)
        self.assertNotIn('SECRET_BODY_123', audit)
        self.assertNotIn('SECRET_KEYWORD_123', audit)


def test_suite():
    return makeSuite(TracMCPTestCase)
