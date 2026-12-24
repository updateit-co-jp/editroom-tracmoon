# -*- coding: utf-8 -*-
#
# Copyright (c) 2026 update it, Inc. All rights reserved.
#
# This program and the accompanying materials are made available under the
# terms of the Modified BSD License which accompanies this distribution in
# COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.

import contextlib
import io
import tempfile
import unittest
from base64 import b64encode
from pathlib import Path
from unittest.mock import patch
from wsgiref.headers import Headers
from wsgiref.util import setup_testing_defaults

from trac.perm import PermissionSystem
from trac.test import EnvironmentStub, makeSuite, rmtree
from trac.ticket.model import Ticket
from trac.util import md5crypt
from trac.web.main import dispatch_request
from trac.web.standalone import AuthenticationMiddleware, BasePathMiddleware, \
                                TracEnvironMiddleware, parse_args
from tracopt.mcp.web_ui import TracMCPModule


class DigestPublicUrlTestCase(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        rmtree(self.dir)

    def _parse(self, *args):
        return parse_args(['-s', self.dir] + list(args))

    def _parse_error(self, url):
        with contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit):
            self._parse('--digest-public-url=' + url)

    def test_default(self):
        self.assertIsNone(self._parse().digest_public_url)

    def test_valid_url(self):
        url = self._parse('--digest-public-url=https://trac.example.org:8443'
                          '/trac').digest_public_url
        self.assertEqual('https', url.scheme)
        self.assertEqual('trac.example.org:8443', url.netloc)
        self.assertEqual('/trac', url.path)

    def test_invalid_url(self):
        for url in ('/trac', 'ftp://trac.example.org/trac',
                    'https:///trac', 'https://user@trac.example.org/trac',
                    'https://trac.example.org/trac?a=1',
                    'https://trac.example.org/trac#a',
                    'https://trac.example.org:port/trac',
                    'https://trac.example.org/t rac'):
            self._parse_error(url)

    def test_middleware_passes_public_url_to_auth(self):
        url = self._parse('--digest-public-url=https://trac.example.org/trac'
                          ).digest_public_url
        seen = []

        class Auth(object):
            def do_auth(self, environ, start_response):
                seen.append(environ.get('trac.digest_public_url'))
                return 'user1'

        app = AuthenticationMiddleware(lambda environ, sr: [], {'*': Auth()},
                                       'proj', url)
        app({'PATH_INFO': '/login'}, None)
        app({'PATH_INFO': '/wiki'}, None)
        self.assertEqual([url], seen)


class MCPBasicAuthenticationTestCase(unittest.TestCase):

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.envs = {}
        for project in ('alpha', 'beta'):
            path = self.root / project
            path.mkdir()
            env = EnvironmentStub(default_data=True, path=str(path),
                                  enable=['trac.*', TracMCPModule])
            # Cleanups run LIFO: reset the test tables, then close pooled
            # DB handles before TemporaryDirectory removes the files.
            self.addCleanup(env.shutdown)
            self.addCleanup(env.reset_db)
            env.config.set('trac-mcp', 'enabled', True)
            env.config.set('trac', 'base_url',
                           'https://trac.example.org/trac/' + project)
            self.envs[str(path)] = env

        self.auth_path = self.root / 'htpasswd'
        self.auth_path.write_text('reader:%s\n' %
                                  md5crypt('test-password', 'test', '$apr1$'),
                                  encoding='utf-8')
        self.alpha_auth_path = self.root / 'alpha-htpasswd'
        alpha_hash = md5crypt('alpha-password', 'test', '$apr1$')
        self.alpha_auth_path.write_text(
            'reader:%s\nlimited:%s\n' % (alpha_hash, alpha_hash),
            encoding='utf-8')

    def _app(self, *options, single=False):
        env_args = (['-s', str(self.root / 'alpha')] if single else
                    ['-e', str(self.root)])
        args = parse_args(env_args + ['--base-path', '/trac',
                          '--basic-auth', '*,%s,default' % self.auth_path,
                          '--basic-auth', 'alpha,%s,alpha' %
                          self.alpha_auth_path, *options])
        envs = TracEnvironMiddleware(dispatch_request, args.env_parent_dir,
                                     args.envs, args.single_env)
        auth = AuthenticationMiddleware(
            envs, args.auths, 'alpha' if single else None,
            mcp_trust_loopback_proxy=args.mcp_trust_loopback_proxy)
        return BasePathMiddleware(auth, args.base_path)

    def _request(self, app, path, password=None, *, username='reader',
                 payload=None, method='POST', **overrides):
        body = payload or b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
        environ = {}
        setup_testing_defaults(environ)
        environ.update({'PATH_INFO': path, 'REQUEST_METHOD': method,
                        'CONTENT_TYPE': 'application/json',
                        'CONTENT_LENGTH': str(len(body)),
                        'REMOTE_ADDR': '127.0.0.1', 'HTTPS': 'yes',
                        'wsgi.url_scheme': 'https', 'wsgi.run_once': True,
                        'wsgi.input': io.BytesIO(body)})
        if password is not None:
            credentials = b64encode(f'{username}:{password}'.encode()).decode()
            environ['HTTP_AUTHORIZATION'] = 'Basic ' + credentials
        environ.update(overrides)
        response = {}
        data = io.BytesIO()

        def start_response(status, headers, exc_info=None):
            response.update(status=int(status.split()[0]),
                            headers=Headers(headers))
            return data.write

        with patch('trac.web.main.open_environment',
                   side_effect=lambda path, **kw: self.envs[path]):
            for chunk in app(environ, start_response):
                data.write(chunk)
        return (response['status'], response['headers'], data.getvalue(),
                environ.get('REMOTE_USER'))

    def test_project_auth_overrides_wildcard(self):
        app = self._app()
        cases = (('alpha', None, 401, 'alpha'),
                 ('alpha', 'test-password', 401, 'alpha'),
                 ('alpha', 'alpha-password', 200, None),
                 ('beta', 'test-password', 200, None),
                 ('beta', 'alpha-password', 401, 'default'))
        for project, password, expected, realm in cases:
            with self.subTest(project=project, expected=expected, realm=realm):
                status, headers, body, user = self._request(
                    app, '/trac/' + project + '/mcp', password)
                self.assertEqual(expected, status)
                if realm:
                    self.assertEqual('Basic realm="%s"' % realm,
                                     headers.get('WWW-Authenticate'))
                    self.assertIsNone(user)
                else:
                    self.assertEqual('reader', user)
                    self.assertIn(b'"tools"', body)

        status, headers, _, user = self._request(
            app, '/trac/alpha/mcp', HTTP_REMOTE_USER='reader',
            HTTP_X_REMOTE_USER='reader',
            **{'trac.request_target': '/trac/alpha/mcp'})
        self.assertEqual(401, status)
        self.assertEqual('close', headers.get('Connection'))
        self.assertIsNone(user)

    def test_basic_identity_uses_trac_permissions(self):
        app = self._app(single=True)
        env = self.envs[str(self.root / 'alpha')]
        permissions = PermissionSystem(env)
        permissions.revoke_permission('anonymous', 'TICKET_VIEW')
        permissions.grant_permission('reader', 'TICKET_VIEW')
        ticket = Ticket(env)
        ticket['summary'] = 'Visible after permission grant'
        ticket.insert()
        payload = (b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":'
                   b'{"name":"trac_get_ticket","arguments":{"ticket_id":%d}}}'
                   % ticket.id)
        status, _, denied, _ = self._request(
            app, '/trac/mcp', 'alpha-password', username='limited',
            payload=payload)
        self.assertEqual(200, status)
        self.assertIn(b'Resource not found or not visible', denied)
        status, _, allowed, _ = self._request(
            app, '/trac/mcp', 'alpha-password', payload=payload)
        self.assertEqual(200, status)
        self.assertIn(b'Visible after permission grant', allowed)

    def test_disabled_mcp_and_web_ui(self):
        app = self._app()
        env = self.envs[str(self.root / 'alpha')]
        env.config.set('trac-mcp', 'enabled', False)
        for path, expected in (('/mcp', 404), ('/timeline', 200)):
            status, headers, _, user = self._request(
                app, '/trac/alpha' + path, 'alpha-password', method='GET')
            self.assertEqual(expected, status)
            self.assertNotIn('WWW-Authenticate', headers)
            self.assertIsNone(user)
        status, headers, _, user = self._request(
            app, '/trac/alpha/login', 'alpha-password', method='GET')
        self.assertEqual(302, status)
        self.assertEqual('reader', user)
        self.assertTrue(any(cookie.startswith('trac_auth=')
                            for cookie in headers.get_all('Set-Cookie')))

    def test_proxied_https_requires_explicit_loopback_trust(self):
        plain = self._app()
        proxy = self._app('--hostname', '127.0.0.1',
                          '--mcp-trust-loopback-proxy')
        for app, address, scheme, expected in (
                (plain, '127.0.0.1', 'https', 403),
                (proxy, '192.0.2.1', 'https', 403),
                (proxy, '127.0.0.1', 'https,http', 403),
                (proxy, '127.0.0.1', 'https', 200)):
            with self.subTest(address=address, scheme=scheme, expected=expected):
                status, headers, _, _ = self._request(
                    app, '/trac/beta/mcp', 'test-password', HTTPS='',
                    REMOTE_ADDR=address, HTTP_X_FORWARDED_PROTO=scheme,
                    **{'wsgi.url_scheme': 'https' if scheme == 'https'
                       else 'http'})
                self.assertEqual(expected, status)
                self.assertNotIn('WWW-Authenticate', headers)
        with contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit):
            self._app('--hostname', '0.0.0.0', '--mcp-trust-loopback-proxy')

    def test_insecure_http_requires_explicit_opt_in(self):
        app = self._app()
        for env in self.envs.values():
            env.config.set('trac', 'base_url',
                           'http://trac.example.org/trac/beta')
        for allow, expected in ((False, 403), (True, 200)):
            for env in self.envs.values():
                env.config.set('trac-mcp', 'allow_insecure_http', allow)
            with self.subTest(allow=allow):
                status, headers, _, _ = self._request(
                    app, '/trac/beta/mcp', 'test-password', HTTPS='',
                    REMOTE_ADDR='192.0.2.10',
                    **{'wsgi.url_scheme': 'http'})
                self.assertEqual(expected, status)
                self.assertNotIn('WWW-Authenticate', headers)
        # Without credentials the client still gets a Basic challenge.
        status, headers, _, _ = self._request(
            app, '/trac/beta/mcp', None, HTTPS='', REMOTE_ADDR='192.0.2.10',
            **{'wsgi.url_scheme': 'http'})
        self.assertEqual(401, status)
        self.assertIn('Basic', headers['WWW-Authenticate'])

    def test_trust_loopback_proxy_accepts_localhost_hostname(self):
        for hostname in ('localhost', 'LOCALHOST', '127.0.0.1', '::1'):
            with self.subTest(hostname=hostname):
                args = parse_args(['-e', str(self.root), '--hostname',
                                   hostname, '--mcp-trust-loopback-proxy'])
                self.assertTrue(args.mcp_trust_loopback_proxy)

    def test_external_wsgi_identity_still_works(self):
        for external_env, expected in (({'REMOTE_USER': 'reader'}, 200),
                                       ({'HTTP_X_REMOTE_USER': 'reader'}, 401)):
            status, headers, _, _ = self._request(
                dispatch_request, '/mcp', 'alpha-password',
                **{'trac.env_path': str(self.root / 'alpha'),
                   'mod_wsgi.version': (5, 0), **external_env})
            self.assertEqual(expected, status)
            self.assertNotIn('WWW-Authenticate', headers)


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(DigestPublicUrlTestCase))
    suite.addTest(makeSuite(MCPBasicAuthenticationTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
