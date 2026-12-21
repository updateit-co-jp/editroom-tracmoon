# -*- coding: utf-8 -*-
#
# Copyright (c) 2026 update it, Inc. All rights reserved.
#
# This program and the accompanying materials are made available under the
# terms of the Modified BSD License which accompanies this distribution in
# COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from trac.tests import functional
from trac.tests.functional.better_twill import Proxy


@unittest.skipUnless(functional.selenium, 'Selenium not installed')
class BrowserShutdownTestCase(unittest.TestCase):

    def setUp(self):
        self.suite = functional.FunctionalTestSuite()
        self.backend = self.suite._testenv = Mock()
        self.proxy = Proxy()
        self.enterContext(patch.object(functional, 'tc', self.proxy))
        self.driver = self.proxy.driver = Mock()
        self.server = self.proxy.proxy_server = Mock()
        self.thread = self.proxy.proxy_thread = Mock()
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.proxy.tmpdir = str(self.directory)

    def test_finish_requests_before_removing_directory(self):
        def finish_request():
            self.backend.close.assert_not_called()
            (self.directory / 'response').write_bytes(b'last response')

        def quit_browser():
            self.server.shutdown.assert_not_called()
            finish_request()

        self.driver.quit.side_effect = quit_browser
        self.server.server_close.side_effect = finish_request
        self.suite.tearDown()
        self.proxy.close()  # Closing twice must be safe.
        self.assertFalse(self.directory.exists())
        self.driver.quit.assert_called_once_with()
        self.server.shutdown.assert_called_once_with()
        self.server.server_close.assert_called_once_with()
        self.thread.join.assert_called_once_with()
        self.backend.close.assert_called_once_with()

    def test_quit_failure_is_reported_after_cleanup(self):
        self.driver.quit.side_effect = RuntimeError('quit failed')
        with self.assertRaisesRegex(RuntimeError, 'quit failed'):
            self.suite.tearDown()
        self.thread.join.assert_called_once_with()
        self.backend.close.assert_called_once_with()
        self.assertFalse(self.directory.exists())

    def test_partial_startup_does_not_wait_for_unstarted_server(self):
        self.proxy.driver = self.proxy.proxy_thread = None
        self.suite.env_class = Mock(return_value=self.backend)
        with patch.object(functional, 'create_file'), \
                patch.object(self.proxy, 'init',
                             side_effect=RuntimeError('start failed')), \
                self.assertRaisesRegex(RuntimeError, 'start failed'):
            self.suite.setUp()
        self.server.shutdown.assert_not_called()
        self.server.server_close.assert_called_once_with()
        self.backend.close.assert_called_once_with()
        self.assertFalse(self.directory.exists())


def test_suite():
    return unittest.defaultTestLoader.loadTestsFromTestCase(
        BrowserShutdownTestCase)
