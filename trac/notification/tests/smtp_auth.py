# -*- coding: utf-8 -*-
#
# Copyright (c) 2026 update it, Inc. All rights reserved.
#
# This program and the accompanying materials are made available under the
# terms of the Modified BSD License which accompanies this distribution in
# COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.

import unittest
from unittest.mock import patch

from trac.config import ConfigurationError
from trac.notification.mail import SmtpEmailSender
from trac.test import EnvironmentStub, makeSuite


class SmtpEmailSenderTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        self.addCleanup(self.env.reset_db)
        self.sender = SmtpEmailSender(self.env)

    def test_remote_authentication_requires_tls(self):
        self.env.config.set('notification', 'smtp_server', 'smtp.example.org')
        self.env.config.set('notification', 'smtp_user', 'trac')
        with patch('trac.notification.mail.smtplib.SMTP') as smtp:
            with self.assertRaises(ConfigurationError):
                self.sender.send('from@example.org', ['to@example.org'],
                                 'test')
            smtp.assert_not_called()

    def test_loopback_authentication_without_tls(self):
        self.env.config.set('notification', 'smtp_user', 'trac')
        with patch('trac.notification.mail.smtplib.SMTP') as smtp:
            for host in ('localhost', '127.0.0.1', '::1'):
                with self.subTest(host=host):
                    smtp.reset_mock()
                    self.env.config.set('notification', 'smtp_server', host)
                    self.sender.send('from@example.org', ['to@example.org'],
                                     'test')
                    smtp.return_value.login.assert_called_once_with('trac', '')


def test_suite():
    return makeSuite(SmtpEmailSenderTestCase)
