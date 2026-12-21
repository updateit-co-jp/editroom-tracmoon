#!/usr/bin/env python3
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

import unittest
try:
    import pygments
    have_pygments = True
except ImportError:
    have_pygments = False

from trac.tests.functional import FunctionalTestCaseSetup, tc


class TestPreviewLineNumbers(FunctionalTestCaseSetup):
    def runTest(self):
        """Hide and restore line links without tabbing through the file."""
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.keys import Keys

        page = self._tester.create_wiki_page()
        filename = self._tester.attach_file_to_wiki(
            page, data='alpha\nbeta\ngamma\n', filename='sample.txt')
        tc.go('%s/attachment/wiki/%s/%s' %
              (self._tester.url, page, filename))
        driver = tc.driver
        preview = driver.find_element('css selector', '#preview table.code')
        line = preview.find_element('css selector', '#L1 a')
        driver.execute_script('arguments[0].focus()', line)
        ActionChains(driver).key_down(Keys.SHIFT).send_keys(Keys.TAB) \
            .key_up(Keys.SHIFT).perform()
        hide = driver.switch_to.active_element
        self.assertEqual('button', hide.tag_name)
        self.assertIn('Line', hide.accessible_name)
        hide.send_keys(Keys.ENTER)
        self.assertFalse(line.is_displayed())
        restore = driver.switch_to.active_element
        self.assertEqual('button', restore.tag_name)
        self.assertIn('Line', restore.accessible_name)
        self.assertEqual(['alpha', 'beta', 'gamma'], [
            cell.text for cell in preview.find_elements('css selector',
                                                       'tbody td')])
        restore.send_keys(Keys.SPACE)
        self.assertEqual(hide, driver.switch_to.active_element)
        self.assertTrue(line.is_displayed())
        hide.send_keys(Keys.TAB)
        self.assertEqual(line, driver.switch_to.active_element)


class TestSyntaxHighlightingPreferences(FunctionalTestCaseSetup):
    def runTest(self):
        """Set preferences for syntax highlighting."""
        self._tester.go_to_preferences("Syntax Highlighting")
        tc.find('<option value="">Default: Trac</option>')
        tc.notfind('<option selected="selected" value="')
        driver = tc.driver
        selection = driver.find_element('id', 'pygment_theme')
        preview = driver.find_element('id', 'trac-pygments-preview')
        self.assertEqual('off', selection.get_attribute('autocomplete'))
        self.assert_preview_style(preview, 'trac')
        tc.formvalue('userprefs', 'style', 'Emacs')
        self.assert_preview_style(preview, 'emacs')
        tc.formvalue('userprefs', 'style', '')
        self.assert_preview_style(preview, 'trac')
        tc.formvalue('userprefs', 'style', 'Emacs')
        tc.submit()
        tc.find('<option selected="selected" value="emacs">')
        preview = driver.find_element('id', 'trac-pygments-preview')
        self.assert_preview_style(preview, 'emacs')

    def assert_preview_style(self, preview, style):
        classes = preview.get_attribute('class').split()
        self.assertEqual(['trac-pygments-' + style],
                         [c for c in classes if c.startswith('trac-pygments-')])


def functionalSuite(suite=None):
    if not suite:
        import trac.tests.functional
        suite = trac.tests.functional.functionalSuite()
    suite.addTest(TestPreviewLineNumbers())
    if have_pygments:
        suite.addTest(TestSyntaxHighlightingPreferences())
    return suite


test_suite = functionalSuite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
