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
import textwrap
import time
import unittest

from datetime import timedelta
from io import BytesIO

from trac.attachment import Attachment
from trac.mimeview.api import get_pygments_renderer
from trac.test import locale_en
from trac.ticket.model import Milestone, Ticket
from trac.tests.contentgen import random_sentence, random_unique_camel, \
                                  random_word
from trac.tests.functional import FunctionalTestCaseSetup, b, \
                                  internal_error, regex_owned_by, tc
from trac.util import create_file
from trac.util.datefmt import datetime_now, format_datetime, localtz, utc
from trac.web.session import DetachedSession


def find_field_deleted(name, find=True):
    markup = ('<td>[ \n]+'
              '<span class="trac-field-deleted">%s</span>'
              '[ \n]+</td>' % name)
    if find:
        tc.find(markup)
    else:
        tc.notfind(markup)


def find_field_change(old_name, new_name, find=True):
    markup = ('<span class="trac-field-old">%s</span>'
              '[ \n]+→[ \n]+'
              '<span class="trac-field-new">%s</span>'
              % (old_name, new_name))
    if find:
        tc.find(markup)
    else:
        tc.notfind(markup)


class TestTickets(FunctionalTestCaseSetup):
    def runTest(self):
        """Create a ticket and comment on it."""
        # TODO: this should be split into multiple tests
        id = self._tester.create_ticket()
        self._tester.add_comment(id)


class TestTicketDetailWidth(FunctionalTestCaseSetup):

    def runTest(self):
        """Existing tickets use more room without widening the create page."""
        tid = self._tester.create_ticket()
        window = b.driver.get_window_size()
        try:
            b.driver.set_window_size(1440, window['height'])
            self._tester.go_to_ticket(tid)
            desktop = self.measure('detail, desktop')
            b.driver.set_window_size(1920, window['height'])
            self.assertAlmostEqual(desktop, self.measure('detail, wide'),
                                   delta=1)
            b.driver.set_window_size(1440, window['height'])
            tc.go(self._tester.url + '/newticket')
            create = self.measure('new, desktop')
            self.assertGreater(desktop, create * 1.35)
            b.driver.set_window_size(510, window['height'])
            new_narrow = self.measure('new, narrow')
            self._tester.go_to_ticket(tid)
            detail_narrow = self.measure('detail, narrow')
            self.assertAlmostEqual(detail_narrow, new_narrow, delta=1)
        finally:
            b.driver.set_window_size(window['width'], window['height'])

    def measure(self, label):
        width, left, right, viewport = b.driver.execute_script("""
          var rect = document.getElementById('content').getBoundingClientRect();
          return [rect.width, rect.left, rect.right,
                  document.documentElement.clientWidth];
        """)
        self.assertGreaterEqual(left, 0, label)
        self.assertLessEqual(right, viewport + 1, label)
        return width


class TestTicketMaxSummarySize(FunctionalTestCaseSetup):
    def runTest(self):
        """Test `[ticket] max_summary_size` option.
        https://trac.edgewall.org/ticket/11472"""
        prev_max_summary_size = \
            self._testenv.get_config('ticket', 'max_summary_size')
        short_summary = "abcdefghijklmnopqrstuvwxyz"
        long_summary = short_summary + "."
        max_summary_size = len(short_summary)
        warning_message = "The ticket field <strong>summary</strong> is " \
                          "invalid: Must be less than or equal to %d " \
                          "characters" % max_summary_size
        self._testenv.set_config('ticket', 'max_summary_size',
                                 str(max_summary_size))
        try:
            self._tester.create_ticket(short_summary)
            tc.find(short_summary)
            tc.notfind(warning_message)
            self._tester.go_to_front()
            tc.follow(r"\bNew Ticket\b")
            tc.notfind(internal_error)
            tc.url(self._tester.url + '/newticket', regexp=False)
            tc.formvalue('propertyform', 'field_summary', long_summary)
            tc.submit('submit')
            tc.url(self._tester.url + '/newticket#ticket', regexp=False)
            tc.find(warning_message)
        finally:
            self._testenv.set_config('ticket', 'max_summary_size',
                                     prev_max_summary_size)


class TestTicketAddAttachment(FunctionalTestCaseSetup):
    def runTest(self):
        """Add attachment to a ticket. Test that the attachment button
        reads 'Attach file' when no files have been attached, and 'Attach
        another file' when there are existing attachments.
        Feature added in https://trac.edgewall.org/ticket/10281"""
        from selenium.webdriver.common.by import By

        id = self._tester.create_ticket()
        tc.find("Attach file")
        tc.toggle_foldable('#attachments .foldable')
        driver = b.driver
        draft = 'Unsaved comment while attaching'
        comment = driver.find_element(By.ID, 'comment')
        driver.execute_script('arguments[0].value = arguments[1]',
                              comment, draft)
        url = driver.current_url
        driver.find_element(By.ID, 'attachfilebutton').click()
        form = driver.find_element(By.ID, 'attachfile-inline')
        self.assertTrue(form.is_displayed())
        filename = 'inline-upload.txt'
        tc.formfile('attachfile-inline', 'attachment', filename,
                    fp=BytesIO(b'inline upload'))
        form.find_element(By.CSS_SELECTOR, 'input[type=submit]').click()
        tc.wait_for(lambda: not form.is_displayed(), timeout=10)
        tc.wait_for(
            lambda: filename in driver.find_element(By.ID, 'attachments').text,
            timeout=10)
        self.assertEqual(url, driver.current_url)
        self.assertEqual(draft, comment.get_property('value'))
        # The upload refreshes an HTML fragment, not the original page
        # returned by the server. Assert against the current DOM.
        self.assertEqual("Attach another file",
                         driver.find_element(By.ID, 'attachfilebutton')
                               .get_property('value'))
        attachments = driver.find_element(By.ID, 'attachments')
        self.assertEqual('(1)', attachments.find_element(
            By.CSS_SELECTOR, 'h3 .trac-count').text)
        self.assertEqual(filename, attachments.find_element(
            By.CSS_SELECTOR, '.trac-attachment-name').text)
        archive = attachments.find_element(
            By.CSS_SELECTOR, 'a[href*="/zip-attachment/ticket/"]')
        self.assertEqual('%s/zip-attachment/ticket/%s/' % (self._tester.url, id),
                         archive.get_attribute('href'))


class TestTicketOptimizeAttachment(FunctionalTestCaseSetup):

    def runTest(self):
        """Choose an oversized PNG and submit a smaller copy with its caption."""
        import struct
        import zlib
        from selenium.webdriver.common.by import By

        tid = self._tester.create_ticket()
        tc.go('%s/attachment/ticket/%s/?action=new' % (self._tester.url, tid))
        driver = b.driver
        field = driver.find_element(By.CSS_SELECTOR,
                                    '#attachment input[type=file]')
        limit = int(field.get_attribute('data-max-size'))

        def chunk(name, data):
            return struct.pack('>I', len(data)) + name + data + \
                   struct.pack('>I', zlib.crc32(name + data))

        # A transparent, uncompressed PNG fits after lossless re-encoding.
        width = height = 512
        source = b'\x89PNG\r\n\x1a\n' + \
                 chunk(b'IHDR', struct.pack('>IIBBBBB', width, height,
                                            8, 6, 0, 0, 0)) + \
                 chunk(b'IDAT', zlib.compress(
                     (b'\0' + b'\x00\x80\xff\x7d' * width) * height, 0)) + \
                 chunk(b'IEND', b'')
        self.assertGreater(len(source), limit)
        tc.formfile('attachment', 'attachment', 'alpha.png',
                    fp=BytesIO(source))
        size = tc.wait_for(lambda: driver.execute_script("""
            const file = arguments[0].files[0];
            return file.size <= arguments[1] && file.size;
        """, field, limit), timeout=15)
        self.assertEqual([width, height, 125], driver.execute_async_script("""
            const done = arguments[1];
            createImageBitmap(arguments[0].files[0]).then(function(image) {
              const ctx = document.createElement('canvas').getContext('2d');
              ctx.drawImage(image, 0, 0);
              done([image.width, image.height, ctx.getImageData(0, 0, 1, 1).data[3]]);
              image.close();
            });
        """, field))
        tc.formvalue('attachment', 'description', 'Caption')
        driver.find_element(By.CSS_SELECTOR,
                            '#attachment .trac-disable-on-submit').click()
        tc.wait_for(lambda: '?action=new' not in driver.current_url, timeout=10)
        env = self._testenv.get_trac_environment()
        attachment = Attachment(env, 'ticket', tid, 'alpha.png')
        self.assertEqual(size, attachment.size)
        self.assertEqual('Caption', attachment.description)


class TestTicketPreview(FunctionalTestCaseSetup):
    def runTest(self):
        """Preview ticket creation"""
        self._tester.go_to_front()
        tc.follow('New Ticket')
        summary = random_sentence(5)
        desc = random_sentence(5)
        tc.formvalue('propertyform', 'field-summary', summary)
        tc.formvalue('propertyform', 'field-description', desc)
        tc.submit('preview')
        tc.url(self._tester.url + '/newticket#ticket', regexp=False)
        tc.find('ticket not yet created')
        tc.find(summary)
        tc.find(desc)


class TestTicketWikiCodeCopy(FunctionalTestCaseSetup):
    def runTest(self):
        """Copy just the code from ticket text, comments and previews."""
        from selenium.webdriver.support.ui import WebDriverWait

        plain = '  日本語 & <tag>\n\n  末尾  \n'
        highlighted = 'print("<>&")\n'
        numbered = 'first\n\n  last  \n'
        description = '{{{\n%s}}}\n\n{{{#!python\n%s}}}' % (
            plain, highlighted)
        tid = self._tester.create_ticket(info={'description': description})
        self._tester.add_comment(tid, '{{{#!default lineno=7\n%s}}}' %
                                 numbered)
        driver = b.driver
        driver.execute_script("""
          // The test server uses a loopback origin. Exercise the HTTP
          // fallback explicitly and capture the text sent to the browser.
          Object.defineProperty(navigator, "clipboard", {value: undefined});
          document.execCommand = function(command) {
            if (command !== "copy")
              throw new Error("Expected copy");
            const field = document.activeElement;
            window.copiedCode = field.value.slice(field.selectionStart,
                                                   field.selectionEnd);
            return true;
          };
        """)
        selector = 'button.trac-code-copy'
        buttons = driver.find_elements('css selector', selector)
        self.assertEqual(3, len(buttons))
        for button, expected in zip(buttons, (plain, highlighted, numbered)):
            button.click()
            self.assertEqual(expected, driver.execute_script(
                'return window.copiedCode'))
            self.assertEqual(button, driver.switch_to.active_element)
            self.assertEqual('done', button.get_attribute('data-state'))
            self.assertEqual('Copied to clipboard', button.find_element(
                'xpath', '../span').get_attribute('textContent'))
        self.assertFalse(driver.find_elements('css selector',
                                             '.trac-code-copy-buffer'))

        preview = '#ticketchange ' + selector
        comment = driver.find_element('id', 'comment')
        comment.send_keys('{{{\npreview code\n}}}')
        button = WebDriverWait(driver, 10).until(
            lambda d: d.find_element('css selector', preview))
        button.click()
        self.assertEqual('preview code\n', driver.execute_script(
            'return window.copiedCode'))
        self.assertEqual(1, len(driver.find_elements('css selector', preview)))

        driver.execute_script('document.execCommand = () => false;')
        button.click()
        status = button.find_element('xpath', '../span')
        WebDriverWait(driver, 10).until(
            lambda d: button.get_attribute('data-state') == 'failed')
        self.assertIn('Copy failed.', status.get_attribute('textContent'))


class MarkdownEditorTestCase(FunctionalTestCaseSetup):
    """Base class for the tests of the Markdown / Trac Wiki switches."""

    def setUp(self):
        super().setUp()
        self._testenv.set_config('trac', 'auto_preview_timeout', '0.25')
        self.reset_text_format()
        self.addCleanup(self.reset_text_format)

    def reset_text_format(self):
        env = self._testenv.get_trac_environment()
        session = DetachedSession(env, 'admin')
        session.pop('ticket_text_format', None)
        session.save()

    # Helpers (selenium is imported on use, the module is also loaded
    # when it isn't installed)

    @property
    def driver(self):
        return b.driver

    def wait(self, condition, timeout=10):
        from selenium.webdriver.support.ui import WebDriverWait
        return WebDriverWait(self.driver, timeout).until(condition)

    def find(self, selector):
        from selenium.webdriver.common.by import By
        return self.driver.find_element(By.CSS_SELECTOR, selector)

    def find_all(self, selector):
        from selenium.webdriver.common.by import By
        return self.driver.find_elements(By.CSS_SELECTOR, selector)

    def switch(self, field):
        return '.trac-format-switch[data-field="%s"]' % field

    def choose(self, field, format):
        self.find('%s [data-format="%s"]' % (self.switch(field),
                                             format)).click()

    def format_of(self, field):
        return self.find('%s input[name="%s_format"]' %
                         (self.switch(field), field)) \
               .get_property('value')

    def wait_for_format(self, field, format):
        self.wait(lambda d: self.format_of(field) == format)

    def type_text(self, selector, text):
        textarea = self.find(selector)
        textarea.clear()
        textarea.send_keys(text)
        return textarea

    def toolbar_displayed(self, textarea_selector):
        return self.driver.execute_script(
            "var t = document.querySelector(arguments[0]);"
            "var bar = null;"
            "document.querySelectorAll('.wikitoolbar').forEach(function(b) {"
            "  if (t.compareDocumentPosition(b) &"
            "      Node.DOCUMENT_POSITION_PRECEDING) bar = b;"
            "});"
            "return !!bar && bar.offsetParent !== null;", textarea_selector)

    def toolbar_button(self, area, style):
        from selenium.webdriver.common.by import By
        toolbar = self.find(area).find_element(
            By.XPATH, 'preceding::div[@class="wikitoolbar"][1]')
        return toolbar.find_element(By.CLASS_NAME, 'trac-wikitoolbar-' + style)

    def select_text(self, area, start, end):
        self.driver.execute_script(
            "arguments[0].focus(); arguments[0].setSelectionRange("
            "arguments[1], arguments[2]);", self.find(area), start, end)

    def expand_modify_ticket(self):
        self.driver.execute_script(
            "document.querySelector('#modify').parentNode.classList.remove('collapsed')")
        self.wait(lambda d: self.find('#modify').is_displayed())

    def error_text(self, field):
        error = self.find('%s .trac-format-error' % self.switch(field))
        return error.text if error.is_displayed() else ''


class TestNativeAutoPreview(MarkdownEditorTestCase):

    def runTest(self):
        """Preview Wiki text and form data in a frame without jQuery."""
        self._tester.go_to_front()
        tc.follow(r"\bNew Ticket\b")
        result = self.driver.execute_async_script(r"""
          const done = arguments[arguments.length - 1];
          const frame = document.createElement("iframe");
          document.body.append(frame);
          const w = frame.contentWindow;
          const doc = w.document;
          w.Trac = Trac;
          w.form_token = form_token;
          w.auto_preview_timeout = 0.05;
          const script = doc.createElement("script");
          script.src = document.querySelector('script[src*="/auto_preview.js"]').src;
          const timer = setTimeout(() => finish("Preview timed out"), 6000);
          function finish(value) {
            clearTimeout(timer);
            frame.remove();
            done(value);
          }
          script.onerror = () => finish("Script failed to load");
          script.onload = function() {
            if (w.jQuery || !w.TracPreview)
              return finish("Expected a native preview API");
            doc.body.innerHTML = '<form method="post">' +
              '<input name="action" value="leave">' +
              '<input name="col" value="a"><input name="col" value="b">' +
              '<input name="ignored" disabled><input name="file" type="file">' +
              '<input name="__FORM_TOKEN"><textarea name="text"></textarea>' +
              '</form><textarea id="wiki"></textarea><div id="preview"></div>';
            const form = doc.querySelector("form");
            form.setAttribute("action", argumentsForRender);
            form.elements.namedItem("__FORM_TOKEN").value = form_token;
            const draft = form.elements.namedItem("text");
            const wiki = doc.querySelector("#wiki");
            const render = w.TracPreview.showOnPreview("#preview");
            const draftText = "日本語 &+%\n二行目";
            w.TracPreview.autoSubmit(form, {preview: "1"}, (data, reply) => {
              const fields = data.filter(item => item.name !== "__FORM_TOKEN");
              const parent = doc.createElement("div");
              parent.innerHTML = reply;
              if (!parent.textContent.includes("日本語 &+%"))
                return finish("Form did not reach the renderer");
              w.TracPreview.autoPreview(wiki, argumentsForRender, {realm: "wiki"},
                (area, text, rendered) => {
                  render(area, text, rendered);
                  const preview = doc.querySelector("#preview");
                  finish([fields, preview.querySelector("strong")?.textContent]);
                });
              wiki.value = "'''Wiki preview'''";
              wiki.dispatchEvent(new w.Event("input"));
            });
            draft.value = draftText;
            draft.dispatchEvent(new w.Event("input"));
          };
          const argumentsForRender = arguments[0];
          doc.head.append(script);
        """, self._tester.url + '/wiki_render')
        self.assertEqual([[{'name': 'action', 'value': 'leave'},
                           {'name': 'col', 'value': 'a'},
                           {'name': 'col', 'value': 'b'},
                           {'name': 'text', 'value': '日本語 &+%\r\n二行目'},
                           {'name': 'preview', 'value': '1'}],
                          'Wiki preview'], result)


class TestTicketAutoPreviewRetry(MarkdownEditorTestCase):

    def runTest(self):
        """Preview queued edits after a failed ticket preview request."""
        self._tester.go_to_front()
        tc.follow(r"\bNew Ticket\b")
        area = self.find('#field-description')
        self.driver.execute_script("""
          const original = window.fetch;
          window.failedPreview = null;
          window.fetch = function(url, options) {
            if (options && options.body instanceof URLSearchParams &&
                options.body.has("preview")) {
              window.fetch = original;
              return new Promise((resolve, reject) => {
                window.failedPreview = () => reject(new Error("Offline"));
              });
            }
            return original.apply(this, arguments);
          };
          arguments[0].focus();
          arguments[0].value = 'Earlier preview';
          arguments[0].dispatchEvent(new Event('input', {bubbles: true}));
        """, area)
        self.wait(lambda d: d.execute_script(
            "return typeof window.failedPreview === 'function'"))
        self.driver.execute_script("""
          arguments[0].value = 'Queued preview after failure';
          arguments[0].dispatchEvent(new Event('input', {bubbles: true}));
          window.failedPreview();
        """, area)
        self.wait(lambda d: 'Queued preview after failure' in
                  self.find('#ticket .description').text)


class TestTicketAutoPreviewStale(MarkdownEditorTestCase):

    def runTest(self):
        """Do not render an older draft if another edit is already queued."""
        self._tester.go_to_front()
        tc.follow(r"\bNew Ticket\b")
        area = self.find('#field-description')
        self.driver.execute_script("""
          const original = window.fetch;
          window.delayedPreview = null;
          window.fetch = function(url, options) {
            if (options && options.body instanceof URLSearchParams &&
                options.body.has("preview")) {
              window.fetch = original;
              return new Promise((resolve, reject) => {
                window.delayedPreview = html => resolve(new Response(html));
              });
            }
            return original.apply(this, arguments);
          };
          arguments[0].focus();
          arguments[0].value = 'Older draft';
          arguments[0].dispatchEvent(new Event('input', {bubbles: true}));
        """, area)
        self.wait(lambda d: d.execute_script(
            "return typeof window.delayedPreview === 'function'"))
        old_preview_displayed = self.driver.execute_async_script("""
          arguments[0].value = 'Current draft';
          arguments[0].dispatchEvent(new Event('input', {bubbles: true}));
          window.delayedPreview('<div id="ticket">Stale response</div>');
          const done = arguments[arguments.length - 1];
          setTimeout(() => done(document.querySelector('#ticket')
                               .textContent.includes('Stale response')), 0);
        """, area)
        self.assertFalse(old_preview_displayed)
        self.wait(lambda d: 'Current draft' in self.find('#ticket .description').text)


class TestTicketMarkdownNewTicket(MarkdownEditorTestCase):
    def runTest(self):
        """Switch the description of a new ticket between Trac Wiki and
        Markdown, preview it and create the ticket."""
        self._tester.go_to_front()
        tc.follow(r"\bNew Ticket\b")
        field = 'field_description'
        area = '#field-description'
        self.assertEqual('wiki', self.format_of(field))
        self.assertTrue(self.toolbar_displayed(area))

        self.choose(field, 'markdown')
        self.wait_for_format(field, 'markdown')
        self.assertTrue(self.toolbar_displayed(area))

        cases = [
            ('strong', ' bold ', 0, 6, ' **bold** ', 10),
            ('em', 'text', 0, 4, '*text*', 6),
            ('heading', 'Heading', 0, 7, '## Heading\n\n', 12),
            ('link', 'a [b]', 0, 5, r'[a \[b\]]()', 10),
            ('code', '', 0, 0, '```\n\n```\n\n', 4),
            ('code', '```', 0, 3, '````\n```\n````\n\n', 15),
            ('hr', '', 0, 0, '---\n\n', 5),
            ('hr', '    ', 4, 4, '    \n\n---\n\n', 11),
            ('hr', 'beforeafter', 6, 6, 'before\n\n---\n\nafter', 13),
            ('np', 'beforeafter', 6, 6, 'before\n\nafter', 8),
            ('np', 'text', 0, 0, '\n\ntext', 2),
            ('np', '\ntext', 1, 1, '\n\n\ntext', 3),
            ('br', 'beforeafter', 6, 6, 'before\\\nafter', 8),
            ('img', 'alt', 0, 3, '![alt]()', 7),
        ]
        for style, source, start, end, expected, cursor in cases:
            with self.subTest(style=style):
                textarea = self.type_text(area, source)
                self.select_text(area, start, end)
                self.toolbar_button(area, style).click()
                self.assertEqual(expected, textarea.get_property('value'))
                self.assertEqual(cursor,
                                 textarea.get_property('selectionStart'))
                self.assertEqual(cursor,
                                 textarea.get_property('selectionEnd'))

        for style, source, expected, start, end in (
            ('strong', '', '**Example**', 2, 9),
            ('em', '', '*Example*', 1, 8),
            ('strong', '  ', '  **Example**', 4, 11),
        ):
            with self.subTest(empty_selection=style, source=source):
                textarea = self.type_text(area, source)
                self.select_text(area, 0, len(source))
                self.toolbar_button(area, style).click()
                self.assertEqual(expected, textarea.get_property('value'))
                self.assertEqual(start, textarea.get_property('selectionStart'))
                self.assertEqual(end, textarea.get_property('selectionEnd'))

        textarea = self.type_text(area, '    Heading')
        self.select_text(area, 4, 11)
        self.toolbar_button(area, 'heading').click()
        textarea.send_keys("**bold** and link")
        start = textarea.get_property('value').index('link')
        self.select_text(area, start, start + 4)
        self.toolbar_button(area, 'link').click()
        textarea.send_keys("https://e.com/")
        end = len(textarea.get_property('value'))
        self.select_text(area, end, end)
        textarea.send_keys("\n\n| a | b |\n|---|---|\n| 1 | 2 |")
        tc.formvalue('propertyform', 'field_summary', 'Markdown ticket')
        # automatic preview: converted and rendered by the Wiki formatter
        self.wait(lambda d: self.find_all('#ticket .description .searchable h2'))
        self.assertEqual('Heading', self.find('#ticket .description .searchable h2')
                         .get_property('textContent').strip()[:7])
        self.assertEqual(['a', 'b'],
                         [th.get_property('textContent').strip() for th in
                          self.find_all('#ticket .description .searchable th')])
        link = self.find(
            '#ticket .description a.ext-link[href="https://e.com/"]')
        self.assertEqual('link', link.text)

        # back to Trac Wiki
        self.choose(field, 'wiki')
        self.wait_for_format(field, 'wiki')
        self.assertTrue(self.toolbar_displayed(area))
        value = self.find(area).get_property('value')
        self.assertIn("== Heading ==", value)
        self.assertIn("||= a =||= b =||", value)
        self.assertIn("''Example''",
                      self.toolbar_button(area, 'em').get_attribute('title'))

        # create it in Markdown
        self.choose(field, 'markdown')
        self.wait_for_format(field, 'markdown')
        tc.submit('submit')
        tc.url(r'.*/ticket/\d+#ticket')
        self._tester.ticketcount += 1
        self.assertTrue(self.find_all('#ticket .description .searchable h2'))
        self.assertEqual(2, len(self.find_all('#ticket .description .searchable th')))
        # The editor uses the saved preference while the model stores Wiki.
        self.assertEqual('markdown', self.format_of(field))
        self.assertIn("## Heading", self.find(area).get_property('value'))
        env = self._testenv.get_trac_environment()
        ticket = Ticket(env, self._tester.ticketcount)
        self.assertIn("== Heading ==", ticket['description'])


class TestEditorTabOrder(MarkdownEditorTestCase):
    def runTest(self):
        """Visit one toolbar stop per editor, in document order."""
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.keys import Keys

        driver = self.driver

        def check_key(key, expected):
            ActionChains(driver).send_keys(key).perform()
            self.assertEqual(expected, driver.switch_to.active_element)

        self._tester.go_to_wiki('WikiStart')
        tc.submit(formname='modifypage')
        editor = self.find('#text')
        strong = self.toolbar_button('#text', 'strong')
        emphasis = self.toolbar_button('#text', 'em')
        image = self.toolbar_button('#text', 'img')
        self.assertTrue(self.find('.wikitoolbar[role=toolbar]').accessible_name)
        driver.execute_script("arguments[0].focus()", self.find('#editrows'))
        check_key(Keys.TAB, self.find('#sidebyside'))
        check_key(Keys.TAB, strong)
        check_key(Keys.ARROW_RIGHT, emphasis)
        check_key(Keys.END, image)
        check_key(Keys.HOME, strong)
        check_key(Keys.ARROW_LEFT, image)
        check_key(Keys.TAB, editor)
        ActionChains(driver).key_down(Keys.SHIFT).send_keys(Keys.TAB) \
            .key_up(Keys.SHIFT).perform()
        self.assertEqual(image, driver.switch_to.active_element)
        check_key(Keys.ARROW_RIGHT, strong)
        check_key(Keys.TAB, editor)
        check_key(Keys.TAB, self.find('#edit a[href$="/WikiFormatting"]'))

        tc.go(self._tester.url + '/report?action=new')
        driver.execute_script("arguments[0].focus()", self.find('#title'))
        check_key(Keys.TAB, self.toolbar_button('#description', 'strong'))
        check_key(Keys.TAB, self.find('#description'))
        check_key(Keys.TAB, self.find('#edit_report a[href$="/WikiFormatting"]'))
        check_key(Keys.TAB, self.find('#query'))
        check_key(Keys.TAB, self.find('#edit_report a[href$="#QueryLanguage"]'))


class TestTicketFormattingToolbarIcons(MarkdownEditorTestCase):
    def runTest(self):
        """The toolbar stays readable and usable in both themes and formats."""
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.keys import Keys

        tid = self._tester.create_ticket()
        self._tester.go_to_ticket(tid)
        driver = self.driver
        ActionChains(driver).send_keys(Keys.TAB).perform()
        self.assertEqual(self.find('#trac-skip-nav'),
                         driver.switch_to.active_element)
        window = driver.get_window_size()
        area = '#comment'
        try:
            colors = []
            for theme, format, style, key, expected in (
                ('light', 'wiki', 'strong', Keys.SPACE, '**word**'),
                ('dark', 'markdown', 'em', Keys.ENTER, '*word*'),
            ):
                with self.subTest(theme=theme, format=format):
                    driver.execute_script(
                        'localStorage.setItem("trac.theme", arguments[0])',
                        theme)
                    driver.refresh()
                    driver.set_window_size(320, window['height'])
                    self.expand_modify_ticket()
                    self.choose('comment', format)
                    self.wait_for_format('comment', format)
                    editor = self.type_text(area, 'word')
                    self.select_text(area, 0, 4)
                    button = self.toolbar_button(area, style)
                    self.assertEqual('button', button.tag_name)
                    self.assertEqual('button', button.get_attribute('type'))
                    self.assertEqual(button.get_attribute('title'),
                                     button.accessible_name)
                    info = driver.execute_script("""
                        const button = arguments[0], bar = button.parentElement;
                        const buttons = [...bar.querySelectorAll('button')];
                        const box = bar.getBoundingClientRect();
                        const icons = buttons.map(b => b.querySelector('svg'));
                        return [buttons.length, icons.every(icon =>
                            icon.getAttribute('aria-hidden') === 'true' &&
                            icon.getBoundingClientRect().width === 20 &&
                            getComputedStyle(icon).stroke ===
                                getComputedStyle(icon.parentElement).color),
                            buttons.every(b => {
                                const r = b.getBoundingClientRect();
                                return r.width >= 36 && r.height >= 36 &&
                                       r.right <= box.right;
                            }), getComputedStyle(bar).borderTopWidth,
                            getComputedStyle(button).boxShadow];
                    """, button)
                    colors.append(button.value_of_css_property('color'))
                    self.assertEqual([9, True, True, '1px', 'none'], info)
                    button.send_keys(key)
                    self.assertEqual(expected, editor.get_property('value'))
            self.assertEqual(2, len(set(colors)))

            self._tester.go_to_wiki('WikiStart')
            tc.submit(formname='modifypage')
            for style, expected in [('link', '[word]'), ('em', "''word''")]:
                editor = self.type_text('#text', 'word')
                self.select_text('#text', 0, 4)
                button = self.toolbar_button('#text', style)
                button.click()
                self.assertEqual(expected, editor.get_property('value'))
        finally:
            driver.set_window_size(window['width'], window['height'])
            driver.execute_script('localStorage.removeItem("trac.theme")')


class TestTicketMarkdownComment(MarkdownEditorTestCase):
    def runTest(self):
        """Switch, preview and save the comment of a ticket, and keep the
        draft when it can't be converted."""
        tid = self._tester.create_ticket()
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        field = 'comment'
        area = '#comment'
        self.assertEqual('wiki', self.format_of(field))

        # a failing conversion keeps the format and the draft
        unconvertible = "> " * 21 + "quote"
        self.type_text(area, unconvertible)
        self.choose(field, 'markdown')
        self.wait(lambda d: 'too many nested blocks' in self.error_text(field))
        self.assertEqual('wiki', self.format_of(field))
        self.assertEqual(unconvertible,
                         self.find(area).get_property('value'))
        self.assertTrue(self.toolbar_displayed(area))
        # the reason goes away with the next edit
        self.find(area).send_keys("x")
        self.assertEqual('', self.error_text(field))

        # Deliver a delayed response after cancel or a programmatic edit.
        self.type_text(area, "**stale**")
        for cancel in (True, False):
            requests, aborted, busy = self.driver.execute_async_script("""
                const [area, buttonsSelector, cancel, done] = arguments;
                const textarea = document.querySelector(area);
                const buttons = document.querySelector(buttonsSelector);
                const original = window.fetch;
                let requests = 0, aborted = false, reply;
                window.fetch = function(url, options) {
                  const body = options && options.body;
                  if (!(body instanceof URLSearchParams) ||
                      !body.has('convert_field'))
                    return original.apply(this, arguments);
                  requests++;
                  options.signal.addEventListener('abort',
                                                  () => { aborted = true; });
                  // Reply even if the request was aborted.
                  return new Promise(resolve => { reply = resolve; });
                };
                try {
                  buttons.querySelector('[data-format=markdown]').click();
                  const busy = textarea.readOnly;
                  if (cancel)
                    buttons.querySelector('.trac-format-cancel').click();
                  else
                    textarea.value += ' typed meanwhile';
                  reply(new Response(JSON.stringify(
                    {ok: true, format: "markdown", text: "old response"})));
                  setTimeout(() => done([requests, aborted, busy]), 50);
                } finally {
                  window.fetch = original;
                }
            """, area, self.switch(field), cancel)
            self.assertEqual(1, requests)
            self.assertEqual(cancel, aborted)
            self.assertTrue(busy)
            self.assertFalse(self.find(area).get_property('readOnly'))
            self.assertEqual('wiki', self.format_of(field))
            expected = "**stale**" if cancel else "**stale** typed meanwhile"
            self.assertEqual(expected, self.find(area).get_property('value'))

        # Markdown, with an automatic preview
        self.type_text(area, "# Big\n\n* item *one*\n* item two")
        self.choose(field, 'markdown')
        self.wait_for_format(field, 'markdown')
        self.assertTrue(self.toolbar_displayed(area))
        self.type_text(area, "# Big\n\n- item one\n- item two")
        start = len("# Big\n\n- item ")
        self.select_text(area, start, start + 3)
        self.toolbar_button(area, 'em').click()
        self.assertEqual("# Big\n\n- item *one*\n- item two",
                         self.find(area).get_property('value'))
        self.wait(lambda d: self.find_all('#ticketchange li em'))
        self.assertEqual(2, len(self.find_all('#ticketchange li')))

        # saving something that has no Trac Wiki equivalent is refused
        unsupported = "text\n\n```\n```\n"
        self.type_text(area, unsupported)
        tc.submit('preview')
        self.assertIn('Empty code blocks',
                      self.find('#trac-preview-warning').text)
        self.assertEqual('markdown', self.format_of(field))
        self.assertEqual(unsupported,
                         self.find(area).get_property('value').replace(
                             '\r\n', '\n'))
        self.assertTrue(self.toolbar_displayed(area))
        self.assertIn('*Example*',
                      self.toolbar_button(area, 'em').get_attribute('title'))
        tc.submit('submit')
        self.assertIn('Empty code blocks',
                      self.find('#trac-preview-warning').text)
        self.assertFalse(self.find_all('#changelog .comment'))

        # a Markdown comment is saved as Trac Wiki and rendered the same way
        self.type_text(area, "[Example](https://e.com/) <em>it</em>")
        tc.submit('submit')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        self.assertTrue(self.find_all(
            '#changelog .comment a.ext-link[href="https://e.com/"]'))
        self.assertTrue(self.find_all('#changelog .comment em'))
        self.assertEqual('markdown', self.format_of(field))


class TestTicketAttachmentRefreshUsesFragment(MarkdownEditorTestCase):
    def runTest(self):
        """Refresh attachments without requesting the complete ticket."""
        tid = self._tester.create_ticket()
        self._tester.add_comment(tid, 'Existing ticket history')
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        self.find('#trac-up-attachments').click()
        draft = self.find('#comment')
        self.driver.execute_script("""
          arguments[0].value = 'Unsaved comment';
          var fetch = window.fetch;
          window.attachmentRefresh = null;
          window.fetch = function(url, options) {
            return fetch(url, options).then(function(response) {
              response.clone().text().then(function(html) {
                window.attachmentRefresh = [String(url), html];
              });
              return response;
            });
          };
        """, draft)
        self.find('#attachfilebutton').click()
        tc.formfile('attachfile-inline', 'attachment', 'new.txt',
                    fp=BytesIO(b'file'))
        self.find('#attachfile-inline input[type=submit]').click()
        self.wait(lambda d: self.find_all('#attachments .trac-attachment-name'))
        result = self.wait(lambda d: d.execute_script(
            'return window.attachmentRefresh'))
        self.assertIn('action=attachment-list', result[0])
        self.assertIn('new.txt', result[1])
        self.assertNotIn('Existing ticket history', result[1])
        self.assertNotIn('id="changelog"', result[1])
        self.assertEqual('Unsaved comment', draft.get_property('value'))
        self.assertEqual('Attach another file',
                         self.find('#attachfilebutton').get_property('value'))


class TicketEditorDropTestCase(MarkdownEditorTestCase):

    def drop_files(self, selector, image_name):
        self.driver.execute_script("""
          var editor = arguments[0], name = arguments[1];
          var transfer = new DataTransfer();
          var bytes = Uint8Array.from(atob(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGNgYAAAAAMAASsJTYQAAAAASUVORK5CYII='),
            function(c) { return c.charCodeAt(0); });
          transfer.items.add(new File([bytes], name, {type: 'image/png'}));
          transfer.items.add(new File(['hello'], 'notes.txt',
                                      {type: 'text/plain'}));
          editor.dispatchEvent(new DragEvent('drop', {
            bubbles: true, cancelable: true, dataTransfer: transfer
          }));
        """, self.find(selector), image_name)


class TicketImagePasteTestCase(TicketEditorDropTestCase):

    def paste_image(self, selector, padding, mime):
        return self.driver.execute_async_script("""
          var editor = arguments[0], padding = arguments[1], mime = arguments[2];
          var done = arguments[3];
          var canvas = document.createElement('canvas');
          canvas.width = 2560;
          canvas.height = 640;
          var ctx = canvas.getContext('2d');
          ctx.fillStyle = 'rgba(56, 108, 132, 0.5)';
          ctx.fillRect(0, 0, 2560, 640);
          canvas.toBlob(function(blob) {
            function paste(transfer) {
              var event = new ClipboardEvent('paste', {
                bubbles: true, cancelable: true
              });
              // Firefox ignores clipboardData in an untrusted event's
              // constructor. Provide the DataTransfer for this test only.
              Object.defineProperty(event, 'clipboardData', {value: transfer});
              editor.dispatchEvent(event);
              return event.defaultPrevented;
            }
            // A filename with no extension must get the correct image suffix.
            var image = new File([blob, new Uint8Array(padding)], 'clipboard',
                                 {type: blob.type});
            var mixed = new DataTransfer();
            mixed.items.add(image);
            mixed.setData('text/plain', 'Keep ordinary paste');
            var mixedConsumed = paste(mixed);
            var files = new DataTransfer();
            files.items.add(image);
            files.items.add(new File(['notes'], 'notes.txt',
                                     {type: 'text/plain'}));
            editor.readOnly = true;
            var readOnlyConsumed = paste(files);
            editor.readOnly = false;
            done([mixedConsumed, readOnlyConsumed, paste(files), image.size]);
          }, mime);
        """, self.find(selector), padding, mime)

    def check_paste(self, selector, limit, *, oversized):
        mime = 'image/jpeg' if oversized else 'image/png'
        mixed, readonly, consumed, original_size = self.paste_image(
            selector, limit if oversized else 0, mime)
        self.assertFalse(mixed)
        self.assertFalse(readonly)
        self.assertTrue(consumed)
        if oversized:
            self.assertGreater(original_size, limit)
        else:
            self.assertLessEqual(original_size, limit)

    def check_pasted_image(self, selector):
        self.wait(lambda d: d.execute_script("""
          var image = document.querySelector(arguments[0]);
          return image && image.naturalWidth === 1920 &&
                 image.naturalHeight === 480;
        """, selector))


class TestTicketPasteImageOnComment(TicketImagePasteTestCase):

    def runTest(self):
        """Pasted images are optimized, attached once, and inserted as markup."""
        env = self._testenv.get_trac_environment()
        tid = self._tester.create_ticket()
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        self.choose('comment', 'wiki')
        self.wait_for_format('comment', 'wiki')
        comment = self.type_text('#comment', 'Keep this comment')
        limit = env.config.getint('attachment', 'max_size')
        self.check_paste('#comment', limit, oversized=True)
        self.wait(lambda d: 'clipboard.jpg' in comment.get_property('value'),
                  timeout=20)
        draft = comment.get_property('value')
        self.assertIn('Keep this comment', draft)
        self.assertIn('[[Image(ticket:%s:"clipboard.jpg")]]' % tid, draft)
        self.assertEqual(1, draft.count('[[Image('))
        attachments = list(Attachment.select(env, 'ticket', tid))
        self.assertEqual(['clipboard.jpg'], [a.filename for a in attachments])
        self.assertLessEqual(attachments[0].size, limit)
        self.check_pasted_image('#ticketchange .comment img')
        tc.submit('submit')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        self.check_pasted_image('#changelog .comment img')


class TestTicketPasteImagesKeepPosition(TicketImagePasteTestCase):

    def runTest(self):
        """Queued images stay at the paste point while the draft is edited."""
        from selenium.webdriver.common.keys import Keys

        tid = self._tester.create_ticket()
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        self.choose('comment', 'wiki')
        self.wait_for_format('comment', 'wiki')
        comment = self.type_text('#comment', 'bbbbb after')
        self.select_text('#comment', 2, 2)
        consumed = self.driver.execute_script("""
          const editor = arguments[0];
          let first = true;
          window.tracOptimizeAttachmentImage = file => {
            if (!first)
              return Promise.resolve(file);
            first = false;
            return new Promise(resolve => {
              window.finishFirstImage = () => resolve(file);
            });
          };
          const bytes = Uint8Array.from(atob(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGNgYAAAAAMAASsJTYQAAAAASUVORK5CYII='), c => c.charCodeAt(0));
          return ['first.png', 'second.png'].every(name => {
            const data = new DataTransfer();
            data.items.add(new File([bytes], name, {type: 'image/png'}));
            const event = new ClipboardEvent('paste', {
              bubbles: true, cancelable: true
            });
            Object.defineProperty(event, 'clipboardData', {value: data});
            return !editor.dispatchEvent(event);
          });
        """, comment)
        self.assertTrue(consumed)
        self.wait(lambda d: d.execute_script('return !!window.finishFirstImage'))
        self.select_text('#comment', 0, 0)
        comment.send_keys(Keys.DELETE, 'X')
        length = len(comment.get_property('value'))
        self.select_text('#comment', length, length)
        self.driver.execute_script('window.finishFirstImage()')
        self.wait(lambda d: 'second.png' in comment.get_property('value'))
        value = comment.get_property('value')
        self.assertEqual(
            'Xb\n[[Image(ticket:%d:"first.png")]]\n'
            '[[Image(ticket:%d:"second.png")]]\nbbb after' % (tid, tid), value)
        self.assertEqual(len(value), comment.get_property('selectionStart'))
        self.assertEqual(len(value), comment.get_property('selectionEnd'))


class TestTicketPasteCaretAndComposition(TicketImagePasteTestCase):

    def runTest(self):
        """Advance an idle caret, defer IME insertion, and skip ambiguity."""
        for mode, text, offset in (('idle', 'before after', 6),
                                   ('ime', 'before after', 6),
                                   ('ambiguous', 'aaaa', 2)):
            with self.subTest(mode=mode):
                self.check_case(mode, text, offset)

    def check_case(self, mode, text, offset):
        tid = self._tester.create_ticket()
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        self.choose('comment', 'wiki')
        self.wait_for_format('comment', 'wiki')
        comment = self.type_text('#comment', text)
        self.select_text('#comment', offset, offset)
        self.assertTrue(self.driver.execute_script("""
          const editor = arguments[0];
          editor.focus();
          window.tracOptimizeAttachmentImage = file =>
            new Promise(resolve => { window.finishImage = () => resolve(file); });
          const bytes = Uint8Array.from(atob(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGNgYAAAAAMAASsJTYQAAAAASUVORK5CYII='), c => c.charCodeAt(0));
          const data = new DataTransfer();
          data.items.add(new File([bytes], 'paste.png', {type: 'image/png'}));
          const event = new ClipboardEvent('paste', {cancelable: true});
          Object.defineProperty(event, 'clipboardData', {value: data});
          return !editor.dispatchEvent(event);
        """, comment))
        self.wait(lambda d: d.execute_script('return !!window.finishImage'))
        self.driver.execute_script("""
          const editor = arguments[0], mode = arguments[1];
          if (mode === 'ime') {
            editor.setSelectionRange(0, 0);
            editor.dispatchEvent(new CompositionEvent('compositionstart'));
            editor.value = '変換' + editor.value;
            editor.setSelectionRange(2, 2);
            editor.dispatchEvent(new InputEvent('input', {
              inputType: 'insertCompositionText', isComposing: true
            }));
          } else if (mode === 'ambiguous') {
            editor.value = 'aaa';
            editor.dispatchEvent(new InputEvent('input', {inputType: 'historyUndo'}));
          }
          window.finishImage();
        """, comment, mode)
        self.wait(lambda d: self.find_all('#attachments .trac-attachment-name'))
        tag = '[[Image(ticket:%s:"paste.png")]]' % tid
        if mode == 'ambiguous':
            self.assertEqual('aaa', comment.get_property('value'))
            self.assertIn('could not insert', self.find('#comment + p.error').text)
            return
        if mode == 'ime':
            self.assertEqual('変換before after', comment.get_property('value'))
            self.assertEqual(2, comment.get_property('selectionStart'))
            self.driver.execute_script("""
              arguments[0].dispatchEvent(new CompositionEvent('compositionend'));
            """, comment)
        self.wait(lambda d: tag in comment.get_property('value'))
        prefix = '変換before' if mode == 'ime' else 'before'
        self.assertEqual(prefix + '\n' + tag + '\n after',
                         comment.get_property('value'))
        position = 2 if mode == 'ime' else len(prefix) + len(tag) + 2
        self.assertEqual(position, comment.get_property('selectionStart'))
        self.assertEqual(position, comment.get_property('selectionEnd'))


class TestTicketPasteImageOnNewDescription(TicketImagePasteTestCase):

    def runTest(self):
        """Pasted draft images survive preview and upload only on creation."""
        env = self._testenv.get_trac_environment()
        query = "SELECT COUNT(*) FROM attachment"
        count = env.db_query(query)[0][0]
        tc.go(self._tester.url + '/newticket')
        self.type_text('#field-summary', 'Create with a pasted image')
        self.choose('field_description', 'markdown')
        self.wait_for_format('field_description', 'markdown')
        self.type_text('#field-description', '## Draft text')
        limit = env.config.getint('attachment', 'max_size')
        self.check_paste('#field-description', limit, oversized=False)
        self.wait(lambda d: self.find_all('.trac-draft-attachments li'),
                  timeout=20)
        # The actual queued image is selectable before the ticket exists.
        from selenium.webdriver.support.ui import Select
        area = '#field-description'
        self.find(area).send_keys("\n\n")
        self.toolbar_button(area, 'img').click()
        Select(self.find('.trac-image-picker select')).select_by_visible_text(
            'clipboard.png')
        self.find('.trac-image-picker button').click()
        self.assertIn('./clipboard.png', self.find(area).get_property('value'))
        self.check_pasted_image('#ticket .description img[data-trac-draft-image]')
        self.find('#propertyform input[name="preview"]').click()
        self.wait(lambda d: self.find_all('#ticket .description #Drafttext')
                  and self.find('#propertyform input[name="submit"]').is_enabled())
        self.assertEqual(1, len(self.find_all('.trac-draft-attachments li')))
        self.assertEqual(count, env.db_query(query)[0][0])
        self.find('#propertyform input[name="submit"]').click()
        self.wait(lambda d: '/ticket/' in d.current_url)
        self._tester.ticketcount += 1
        tid = int(self.driver.current_url.rsplit('/', 1)[1])
        self.check_pasted_image('#ticket .description img')
        ticket = Ticket(env, tid)
        self.assertEqual(1, ticket['description'].count('[[Image('))
        attachments = list(Attachment.select(env, 'ticket', tid))
        self.assertEqual(['clipboard.png'], [a.filename for a in attachments])
        self.assertLessEqual(attachments[0].size, limit)


class TestTicketOptimizePanelImage(TicketEditorDropTestCase):

    def runTest(self):
        """Retry only a failed file after uploading an optimized panel image."""
        tid = self._tester.create_ticket()
        self._tester.go_to_ticket(tid)
        tc.toggle_foldable('#attachments .foldable')
        self.find('#attachfilebutton').click()
        size, limit = self.driver.execute_async_script("""
          var done = arguments[0], canvas = document.createElement('canvas');
          canvas.width = 1024;
          canvas.height = 512;
          var ctx = canvas.getContext('2d'), pixels = ctx.createImageData(1024, 512);
          var seed = 1;
          for (var i = 0; i < pixels.data.length; i++) {
            seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
            pixels.data[i] = (i % 4 === 3) ? 255 : seed >>> 24;
          }
          ctx.putImageData(pixels, 0, 0);
          canvas.toBlob(function(blob) {
            var limit = window.attachment_dnd.max_size;
            var transfer = new DataTransfer();
            transfer.items.add(new File([blob], 'photo.png', {type: blob.type}));
            transfer.items.add(new File([new Uint8Array(limit + 1)], 'big.txt'));
            var input = document.querySelector('#attachfile-inline input[type=file]');
            input.dispatchEvent(new DragEvent('drop', {
              bubbles: true, cancelable: true, dataTransfer: transfer
            }));
            done([blob.size, limit]);
          });
        """)
        self.assertGreater(size, limit)
        self.find('#attachfile-inline input[type=submit]').click()
        self.wait(lambda d: self.find_all('#attachments .trac-attachment-name'),
                  timeout=20)
        self.assertEqual(['big.txt'], self.driver.execute_script("""
          var input = document.querySelector('#attachfile-inline input[type=file]');
          return Array.from(input.files, file => file.name);
        """))
        env = self._testenv.get_trac_environment()
        attachment = Attachment(env, 'ticket', tid, 'photo.png')
        self.assertGreater(attachment.size, 0)
        self.assertLessEqual(attachment.size, limit)


class TestTicketResizeInlineImage(TicketEditorDropTestCase):

    def runTest(self):
        """Only the inline copy is resized; concurrent drops retain order."""
        tid = self._tester.create_ticket()
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        draft = self.type_text('#comment', 'Keep my text')
        blocked, size = self.driver.execute_async_script("""
          var editor = arguments[0], done = arguments[1];
          var canvas = document.createElement('canvas');
          canvas.width = 2560;
          canvas.height = 640;
          canvas.getContext('2d').fillRect(0, 0, 2560, 640);
          function drop(target, file) {
            var transfer = new DataTransfer();
            transfer.items.add(file);
            target.dispatchEvent(new DragEvent('drop', {
              bubbles: true, cancelable: true, dataTransfer: transfer
            }));
          }
          canvas.toBlob(function(blob) {
            var file = new File([blob], 'chart.png', {type: blob.type});
            drop(document.getElementById('content'), file);
            drop(editor, file);
            drop(editor, new File(['notes'], 'after.txt'));
            var submit = new Event('submit', {bubbles: true, cancelable: true});
            editor.form.dispatchEvent(submit);
            done([submit.defaultPrevented, file.size]);
          });
        """, draft)
        self.assertTrue(blocked)
        self.wait(lambda d: 'after.txt' in draft.get_property('value'),
                  timeout=20)
        text = draft.get_property('value')
        self.assertIn('Keep my text', text)
        self.assertNotIn('chart.png', text)
        self.assertLess(text.index('chart.2.png'), text.index('after.txt'))
        env = self._testenv.get_trac_environment()
        self.assertEqual(size, Attachment(env, 'ticket', tid, 'chart.png').size)
        tc.submit('submit')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        self.wait(lambda d: d.execute_script("""
          var image = document.querySelector('#changelog img');
          return image && image.naturalWidth === 1920 &&
                 image.naturalHeight === 480 &&
                 image.getBoundingClientRect().right <=
                 image.closest('.comment').getBoundingClientRect().right + 1;
        """))


class TestTicketInlineImageFits(TicketEditorDropTestCase):

    def runTest(self):
        """An 800px attachment fits the preview and the saved comment."""
        tid = self._tester.create_ticket()
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        editor = self.type_text('#comment', 'Comment with image')
        size = self.driver.get_window_size()
        try:
            self.driver.set_window_size(790, size['height'])
            self.driver.execute_async_script("""
              var editor = arguments[0], done = arguments[1];
              var canvas = document.createElement('canvas');
              canvas.width = 800;
              canvas.height = 400;
              canvas.getContext('2d').fillRect(0, 0, 800, 400);
              canvas.toBlob(function(blob) {
                var transfer = new DataTransfer();
                transfer.items.add(new File([blob], 'fit.png',
                                            {type: 'image/png'}));
                editor.dispatchEvent(new DragEvent('drop', {
                  bubbles: true, cancelable: true, dataTransfer: transfer
                }));
                done();
              });
            """, editor)
            self.wait(lambda d: 'fit.png' in editor.get_property('value'))
            tc.submit('preview')
            preview = self.check_image('#ticketchange .comment')
            tc.submit('submit')
            tc.url(r'.*/ticket/%s#comment:1' % tid)
            saved = self.check_image('#changelog .comment')
            # The display size must be smaller than the stored image.
            self.assertLess(preview[2], 800)
            self.assertLess(saved[2], 800)
            self.driver.set_window_size(510, size['height'])
            self.assertLess(self.check_image('#changelog .comment')[2],
                            saved[2])
            ticket = Ticket(self._testenv.get_trac_environment(), tid)
            ticket['description'] = '[[Image(ticket:%s:fit.png)]]' % tid
            ticket.save_changes('admin')
            self._tester.go_to_ticket(tid)
            self.check_image('#ticketbox .description .searchable')
        finally:
            self.driver.set_window_size(size['width'], size['height'])

    def check_image(self, selector):
        widths = self.wait(lambda d: d.execute_script("""
          var comment = document.querySelector(arguments[0]);
          var image = comment && comment.querySelector('img');
          if (!image || image.naturalWidth !== 800)
            return false;
          var inner = comment.getBoundingClientRect();
          var box = image.getBoundingClientRect();
          return [inner.right, box.right, box.width, box.height];
        """, selector))
        right, image_right, displayed_width, displayed_height = widths
        self.assertLessEqual(image_right, right + 1, widths)
        self.assertAlmostEqual(displayed_width, displayed_height * 2,
                               delta=2)
        return widths


class TestTicketDropOnComment(TicketEditorDropTestCase):

    def runTest(self):
        """Files dropped on a comment are uploaded and inserted in that draft."""
        tid = self._tester.create_ticket()
        env = self._testenv.get_trac_environment()
        existing = Attachment(env, 'ticket', tid)
        existing.author = 'admin'
        existing.insert('drop.png', BytesIO(b'existing'), 8)
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        self.choose('comment', 'markdown')
        self.wait_for_format('comment', 'markdown')
        self.type_text('#comment', 'Keep my draft')
        self.drop_files('#comment', 'drop.png')
        draft = self.find('#comment')
        self.wait(lambda d: 'notes.txt' in draft.get_property('value'))
        text = draft.get_property('value')
        self.assertIn('Keep my draft', text)
        self.assertIn('![drop.2.png](<', text)
        self.assertIn('[notes.txt](<', text)
        tc.submit('submit')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        self.wait(lambda d: d.execute_script(
            "return document.querySelector('#changelog img')?.naturalWidth === 1"))
        self.assertIn('/notes.txt', self.find(
            '#changelog .comment a[href*="notes.txt"]').get_attribute('href'))


class TestTicketDropInsertHandlerFailure(TicketEditorDropTestCase):

    def runTest(self):
        """An insertion handler failure does not strand the comment draft."""
        tid = self._tester.create_ticket()
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        editor = self.find('#comment')
        self.type_text('#comment', 'Keep this comment')
        self.driver.execute_script("""
          arguments[0].addEventListener('trac:attachment-uploaded', event => {
            event.stopImmediatePropagation();
            throw new Error();
          }, true);
        """, editor)
        self.drop_files('#comment', 'insert-error.png')
        self.wait(lambda d: self.find('#comment + p.error').is_displayed())
        self.wait(lambda d: len(self.find_all('#attachments .trac-attachment-name')) == 2)
        self.assertEqual('Keep this comment', editor.get_property('value'))
        tc.submit('submit')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        self.assertIn('Keep this comment', self.find('#changelog .comment').text)


class TestTicketDropReadOnlyTimeout(TicketEditorDropTestCase):

    def runTest(self):
        """An editor that stays read-only releases the insertion queue."""
        tid = self._tester.create_ticket()
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        editor = self.find('#comment')
        self.type_text('#comment', 'Keep this draft')
        # Set readOnly synchronously after drop, before an upload can complete.
        self.driver.execute_script("""
          var editor = arguments[0];
          var transfer = new DataTransfer();
          transfer.items.add(new File(['notes'], 'wait.txt', {type: 'text/plain'}));
          editor.dispatchEvent(new DragEvent('drop', {
            bubbles: true, cancelable: true, dataTransfer: transfer
          }));
          editor.readOnly = true;
        """, editor)
        self.wait(lambda d: self.find('#comment + p.error').is_displayed())
        self.driver.execute_script('arguments[0].readOnly = false;', editor)
        self.assertEqual('Keep this draft', editor.get_property('value'))
        tc.submit('submit')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        self.assertIn('Keep this draft', self.find('#changelog .comment').text)


class TestTicketDropOnNewDescription(TicketEditorDropTestCase):

    def runTest(self):
        """Draft files survive preview and are sent only when creating."""
        env = self._testenv.get_trac_environment()
        query = "SELECT COUNT(*) FROM ticket"
        count = env.db_query(query)[0][0]
        tc.go(self._tester.url + '/newticket')
        self.type_text('#field-summary', 'New ticket with dropped files')
        self.choose('field_description', 'markdown')
        self.wait_for_format('field_description', 'markdown')
        self.type_text('#field-description', '## Draft text')
        self.drop_files('#field-description', 'preview (1).png')
        self.wait(lambda d: len(self.find_all('.trac-draft-attachments li')) == 2)
        self.assertEqual(count, env.db_query(query)[0][0])
        self.find('#propertyform input[name="preview"]').click()
        self.wait(lambda d: self.find_all('#ticket .description #Drafttext')
                  and self.find('#propertyform input[name="submit"]').is_enabled())
        self.assertEqual(2, len(self.find_all('.trac-draft-attachments li')))
        self.assertEqual(count, env.db_query(query)[0][0])
        self.find('#propertyform input[name="submit"]').click()
        self.wait(lambda d: '/ticket/' in d.current_url)
        self._tester.ticketcount += 1
        self.wait(lambda d: d.execute_script(
            "return document.querySelector('#ticket .description img')?.naturalWidth === 1"))
        self.assertEqual(count + 1, env.db_query(query)[0][0])
        self.assertEqual(2, len(list(Attachment.select(
            env, 'ticket', int(self.driver.current_url.rsplit('/', 1)[1])))))
        self.assertTrue(self.find_all('#ticket .description a[href*="notes.txt"]'))


class TestTicketDraftImagePicker(TicketEditorDropTestCase):

    def runTest(self):
        """Reference queued images once in both formats, preview and retry."""
        from selenium.webdriver.support.ui import Select
        env = self._testenv.get_trac_environment()
        count = env.db_query("SELECT COUNT(*) FROM ticket")[0][0]
        attachments_count = env.db_query("SELECT COUNT(*) FROM attachment")[0][0]
        tc.go(self._tester.url + '/newticket')
        self.type_text('#field-summary', 'Draft image picker')
        area = '#field-description'
        field = 'field_description'
        names = ['image.png', 'image.2.png', '雪 "photo"%22.png']
        self.driver.execute_script("""
          const editor = arguments[0], transfer = new DataTransfer();
          function image(name, width) {
            const canvas = document.createElement('canvas');
            canvas.width = width;
            canvas.height = 1;
            const bytes = Uint8Array.from(atob(
              canvas.toDataURL('image/png').split(',')[1]),
              c => c.charCodeAt(0));
            transfer.items.add(new File([bytes], name, {type:'image/png'}));
          }
          image('image.png', 2);
          image('image.png', 3);
          image('雪 "photo"%22.png', 4);
          transfer.items.add(new File(['notes'], 'notes.txt', {type:'text/plain'}));
          editor.dispatchEvent(new DragEvent('drop', {
            bubbles:true, cancelable:true, dataTransfer:transfer
          }));
        """, self.find(area))
        self.wait(lambda d: len(self.find_all('.trac-draft-attachments li')) == 4)
        self.choose(field, 'markdown')
        self.wait_for_format(field, 'markdown')

        # Reproduce the reported manually entered relative image target.
        self.type_text(area, '![](image.png)\n\n')
        self.toolbar_button(area, 'img').click()
        select = Select(self.find('.trac-image-picker select'))
        self.assertTrue(all(name in [o.text for o in select.options]
                            for name in names))
        self.assertNotIn('notes.txt', [o.text for o in select.options])
        select.select_by_visible_text(names[1])
        self.find('.trac-image-picker button').click()
        self.assertIn('./image.2.png', self.find(area).get_property('value'))

        self.choose(field, 'wiki')
        self.wait_for_format(field, 'wiki')
        self.find(area).send_keys('\n\n')
        self.toolbar_button(area, 'img').click()
        Select(self.find('.trac-image-picker select')).select_by_visible_text(
            names[2])
        self.find('.trac-image-picker button').click()
        self.assertIn('[[Image(./%E9%9B%AA%20%22photo%22%2522.png, nolink)]]',
                      self.find(area).get_property('value'))
        self.choose(field, 'markdown')
        self.wait_for_format(field, 'markdown')

        # Automatic preview renders the actual local blobs, even before
        # clicking Preview or Submit. Distinct widths identify duplicate files.
        def preview_ready(driver):
            return driver.execute_script("""
              const images = [...document.querySelectorAll(
                '#ticket .description img[data-trac-draft-image]')];
              return Object.fromEntries(images.map(img =>
                [img.dataset.tracDraftImage, img.naturalWidth]));
            """) == dict(zip(names, (2, 3, 4)))
        self.wait(preview_ready)
        self.find('#propertyform input[name="preview"]').click()
        self.wait(lambda d: self.find('#propertyform input[name="submit"]')
                  .is_enabled() and preview_ready(d))
        self.assertEqual(attachments_count,
                         env.db_query("SELECT COUNT(*) FROM attachment")[0][0])
        self.assertEqual(count, env.db_query("SELECT COUNT(*) FROM ticket")[0][0])

        # Failed creation must retain the queue, names and preview.
        self.type_text('#field-summary', '')
        self.find('#propertyform input[name="submit"]').click()
        self.wait(lambda d: self.find('.trac-draft-attachments .error')
                  .is_displayed() and self.find(area).is_enabled())
        self.assertEqual(4, len(self.find_all('.trac-draft-attachments li')))
        self.assertEqual(count, env.db_query("SELECT COUNT(*) FROM ticket")[0][0])
        self.type_text('#field-summary', 'Draft image retry')
        self.find('#propertyform input[name="submit"]').click()
        self.wait(lambda d: '/ticket/' in d.current_url)
        self._tester.ticketcount += 1
        tid = int(self.driver.current_url.rsplit('/', 1)[1])
        ticket = Ticket(env, tid)
        self.assertEqual(3, ticket['description'].count('[[Image('))
        self.assertCountEqual(names + ['notes.txt'],
                              [a.filename for a in Attachment.select(
                                  env, 'ticket', tid)])
        self.wait(lambda d: sorted(d.execute_script("""
          return [...document.querySelectorAll('#ticket .description img')]
            .map(img => img.naturalWidth);
        """)) == [2, 3, 4])
        self.assertFalse(self.find_all('#ticket img[data-trac-draft-image]'))


class TestTicketDraftImageRemoval(TicketEditorDropTestCase):

    def runTest(self):
        """Removing a draft attachment does not store it or reuse its name."""
        from selenium.webdriver.support.ui import Select
        env = self._testenv.get_trac_environment()
        count = env.db_query("SELECT COUNT(*) FROM attachment")[0][0]
        tickets = env.db_query("SELECT COUNT(*) FROM ticket")[0][0]
        tc.go(self._tester.url + '/newticket')
        self.type_text('#field-summary', 'Discard this draft')
        area = '#field-description'
        self.drop_files(area, 'image.png')
        self.wait(lambda d: len(self.find_all('.trac-draft-attachments li')) == 2)
        self.wait(lambda d: self.driver.execute_script("""
          return document.querySelector(
            '#ticket .description img[data-trac-draft-image="image.png"]')
            ?.naturalWidth === 1;
        """))
        self.find('.trac-draft-attachments button[aria-label="Remove image.png"]').click()
        self.wait(lambda d: not self.find_all(
            '#ticket .description img[data-trac-draft-image="image.png"]'))
        self.drop_files(area, 'image.png')
        self.wait(lambda d: len(self.find_all('.trac-draft-attachments li')) == 3)
        self.toolbar_button(area, 'img').click()
        options = [o.text for o in Select(
            self.find('.trac-image-picker select')).options]
        self.assertIn('image.2.png', options)
        self.assertNotIn('image.png', options)
        self.find('.trac-image-picker select').send_keys(b.keys.ESCAPE)
        tc.go(self._tester.url + '/wiki')
        self.assertEqual(count, env.db_query("SELECT COUNT(*) FROM attachment")[0][0])
        self.assertEqual(tickets, env.db_query("SELECT COUNT(*) FROM ticket")[0][0])


class TestTicketOptimizeDraftAttachment(TicketEditorDropTestCase):

    def runTest(self):
        """An oversized image queued in the draft uploads on creation only."""
        env = self._testenv.get_trac_environment()
        limit = env.config.getint('attachment', 'max_size')
        query = "SELECT COUNT(*) FROM attachment"
        count = env.db_query(query)[0][0]
        tc.go(self._tester.url + '/newticket')
        self.type_text('#field-summary', 'Create with optimized image')
        editor = self.find('#field-description')
        self.type_text('#field-description', 'Keep the description')
        self.driver.execute_async_script("""
          var editor = arguments[0], limit = arguments[1];
          var done = arguments[arguments.length - 1];
          var canvas = document.createElement('canvas');
          canvas.width = 800;
          canvas.height = 600;
          var ctx = canvas.getContext('2d');
          ctx.fillStyle = '#6a3211';
          ctx.fillRect(0, 0, 800, 600);
          canvas.toBlob(function(blob) {
            var transfer = new DataTransfer();
            transfer.items.add(new File([blob, new Uint8Array(limit)],
                                        'draft-large.jpg',
                                        {type: 'image/jpeg'}));
            editor.dispatchEvent(new DragEvent('drop', {
              bubbles: true, cancelable: true, dataTransfer: transfer
            }));
            done();
          }, 'image/jpeg');
        """, editor, limit)
        self.wait(lambda d: self.find_all('.trac-draft-attachments li'))
        self.assertEqual(count, env.db_query(query)[0][0])
        self.find('#propertyform input[name="submit"]').click()
        self.wait(lambda d: '/ticket/' in d.current_url)
        self._tester.ticketcount += 1
        tid = int(self.driver.current_url.rsplit('/', 1)[1])
        attachment = Attachment(env, 'ticket', tid, 'draft-large.jpg')
        self.assertGreater(attachment.size, 0)
        self.assertLessEqual(attachment.size, limit)
        self.assertIn('Keep the description', self.find('#ticket').text)


class TestTicketDraftImagePickerBeforeSave(TicketEditorDropTestCase):

    def runTest(self):
        """Choose staged image names in both editors and keep names after removal."""
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support.ui import Select
        from urllib.parse import quote

        names = ('image.png', '最終版 "(2), [a]%22.png', 'notes.txt', 'vector.svg')
        env = self._testenv.get_trac_environment()
        count = env.db_query("SELECT COUNT(*) FROM ticket")[0][0]
        tc.go(self._tester.url + '/newticket')
        self.type_text('#field-summary', 'New ticket image picker')
        selector = '#field-description'
        self.choose('field_description', 'wiki')
        self.wait_for_format('field_description', 'wiki')
        self.type_text(selector, '')

        def stage(filenames, paste=False):
            return self.driver.execute_script("""
              const editor = arguments[0], names = arguments[1];
              const data = new DataTransfer();
              const bytes = Uint8Array.from(atob(
                'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGNgYAAAAAMAASsJTYQAAAAASUVORK5CYII='), c => c.charCodeAt(0));
              names.forEach(name => data.items.add(new File(
                name.endsWith('.png') ? [bytes] : ['text'], name,
                {type: name.endsWith('.png') ? 'image/png' : 'text/plain'})));
              let event;
              if (arguments[2]) {
                event = new ClipboardEvent('paste', {bubbles: true,
                                                     cancelable: true});
                Object.defineProperty(event, 'clipboardData', {value: data});
              } else {
                event = new DragEvent('drop', {bubbles: true, cancelable: true,
                                               dataTransfer: data});
              }
              return !editor.dispatchEvent(event);
            """, self.find(selector), filenames, paste)

        def staged_names():
            # Staging a pasted or dropped file redraws the list. Read a
            # single snapshot instead of retaining elements across redraws.
            return self.driver.execute_script(
                '''return Array.from(document.querySelectorAll(
                     'input[name="draft_attachment_name"]'), el => el.value)''')

        self.assertTrue(stage(list(names)))
        self.assertTrue(stage(['image.png'], paste=True))
        expected = list(names) + ['image.2.png']
        self.wait(lambda d: staged_names() == expected)

        picker = '.trac-image-picker'
        button = self.toolbar_button(selector, 'img')
        button.click()
        select_element = self.find(picker + ' select')
        self.assertEqual(['', 'image.png', names[1], 'image.2.png', 'manual'],
                         [option.get_property('value') if i in (0, 4)
                          else option.text
                          for i, option in enumerate(Select(select_element).options)])
        select_element.send_keys(Keys.ESCAPE)
        self.assertFalse(self.find_all(picker))
        self.assertEqual(button, self.driver.switch_to.active_element)
        self.assertEqual('', self.find(selector).get_property('value'))

        button.click()
        Select(self.find(picker + ' select')).select_by_visible_text('image.2.png')
        self.find(picker + ' button').click()
        self.assertEqual('[[Image(./image.2.png, nolink)]]',
                         self.find(selector).get_property('value'))

        self.find('.trac-draft-attachments [aria-label="Remove image.png"]').click()
        self.assertTrue(stage(['image.png']))
        expected = list(names[1:]) + ['image.2.png', 'image.3.png']
        self.wait(lambda d: staged_names() == expected)

        self.choose('field_description', 'markdown')
        self.wait_for_format('field_description', 'markdown')
        value = self.find(selector).get_property('value')
        self.assertIn('image.2.png', value)
        self.select_text(selector, len(value), len(value))
        self.find(selector).send_keys(Keys.END, Keys.ENTER, Keys.ENTER)
        self.toolbar_button(selector, 'img').click()
        select = Select(self.find(picker + ' select'))
        self.assertEqual([names[1], 'image.2.png', 'image.3.png'],
                         [option.text for option in select.options[1:-1]])
        select.select_by_visible_text(names[1])
        self.find(picker + ' button').click()
        self.assertIn('![](./%s)' % quote(names[1], safe=''),
                      self.find(selector).get_property('value'))
        self.assertEqual(count, env.db_query("SELECT COUNT(*) FROM ticket")[0][0])

        self.find('#propertyform input[name="submit"]').click()
        self.wait(lambda d: '/ticket/' in d.current_url)
        self._tester.ticketcount += 1
        tid = int(self.driver.current_url.rsplit('/', 1)[1])
        self.assertEqual(set(expected), {attachment.filename for attachment in
                                        Attachment.select(env, 'ticket', tid)})
        description = Ticket(env, tid)['description']
        self.assertEqual(3, description.count('[[Image('))
        self.assertIn('./' + quote(names[1], safe=''), description)
        self.assertIn('image.2.png', description)
        self.assertIn('image.3.png', description)


class TestTicketStoredImagePicker(MarkdownEditorTestCase):

    def runTest(self):
        """List only image attachments and pick a file uploaded without reload."""
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support.ui import Select

        tid = self._tester.create_ticket()
        env = self._testenv.get_trac_environment()
        special = 'image (2), [a].png'
        images = {special, 'photo.PNG'}
        for name in images | {'notes.txt', 'vector.svg', '.png'}:
            attachment = Attachment(env, 'ticket', tid)
            attachment.author = 'admin'
            attachment.insert(name, BytesIO(b'file'), 4)
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        self.find('#trac-up-attachments').click()

        picker = '.trac-image-picker'
        description = '#field-description'

        def candidates():
            return {option.text for option in
                    Select(self.find(picker + ' select')).options[1:-1]}

        self.choose('field_description', 'wiki')
        self.wait_for_format('field_description', 'wiki')
        self.type_text(description, '')
        button = self.toolbar_button(description, 'img')
        button.click()
        self.assertEqual(images, candidates())
        self.find(picker + ' select').send_keys(Keys.ESCAPE)
        self.assertFalse(self.find_all(picker))
        self.assertEqual(button, self.driver.switch_to.active_element)
        self.assertEqual('', self.find(description).get_property('value'))

        button.click()
        Select(self.find(picker + ' select')).select_by_visible_text('photo.PNG')
        self.find(picker + ' button').click()
        self.assertEqual('[[Image(ticket:%s:"photo.PNG")]]' % tid,
                         self.find(description).get_property('value'))

        self.find('#attachfilebutton').click()
        tc.formfile('attachfile-inline', 'attachment', 'fresh.jpg',
                    fp=BytesIO(b'file'))
        self.find('#attachfile-inline input[type=submit]').click()
        # The uploader replaces the attachment list asynchronously. Inspect
        # the current DOM in one call rather than retaining stale WebElements.
        self.wait(lambda d: d.execute_script(
            "return Array.from(document.querySelectorAll("
            "'#attachments .trac-attachment-name')).some("
            "link => link.textContent === 'fresh.jpg')"))
        self.choose('comment', 'markdown')
        self.wait_for_format('comment', 'markdown')
        self.toolbar_button('#comment', 'img').click()
        self.assertEqual(images | {'fresh.jpg'}, candidates())
        Select(self.find(picker + ' select')).select_by_visible_text('fresh.jpg')
        self.find(picker + ' button').click()
        self.assertIn('![fresh.jpg](<', self.find('#comment').get_property('value'))

        tc.submit('submit')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        self.assertTrue(self.find('#ticket .description img').get_attribute('src')
                        .endswith('/photo.PNG'))
        self.assertTrue(self.find('#changelog .comment img').get_attribute('src')
                        .endswith('/fresh.jpg'))


class TestTicketMarkdownAttachment(MarkdownEditorTestCase):
    def runTest(self):
        """Insert ticket attachments using the row menu and image picker."""
        from selenium.webdriver.support.ui import Select

        tid = self._tester.create_ticket()
        env = self._testenv.get_trac_environment()
        filename = 'image [1], test.png'
        for name in (filename, 'second.png'):
            attachment = Attachment(env, 'ticket', tid)
            attachment.author = 'admin'
            attachment.insert(name, BytesIO(b'image'), 5)
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        self.find('#trac-up-attachments').click()

        picker = '.trac-image-picker'
        description = '#field-description'
        self.type_text(description, '')
        self.toolbar_button(description, 'img').find_element(
            'css selector', 'svg').click()
        select = Select(self.find(picker + ' select'))
        self.assertFalse(self.find(picker + ' button').is_enabled())
        select.select_by_value('manual')
        self.find(picker + ' button').click()
        self.assertEqual('[[Image()]]',
                         self.find(description).get_property('value'))
        self.assertFalse(self.find_all(picker))
        self.type_text(description, '')
        self.toolbar_button(description, 'img').click()
        Select(self.find(picker + ' select')).select_by_visible_text('second.png')
        self.find(picker + ' button').click()
        self.assertEqual('[[Image(ticket:%s:"second.png")]]' % tid,
                         self.find(description).get_property('value'))

        self.choose('comment', 'markdown')
        self.wait_for_format('comment', 'markdown')

        toggle = '#attachments .trac-attachment-actions-toggle'
        menu = '#attachments .trac-attachment-actions-menu'
        self.find(toggle).click()
        self.find(menu + ' [data-insert=link]').click()
        self.find('#comment').send_keys("\n\n")
        self.find(toggle).click()
        self.find(menu + ' [data-insert=image]').click()
        self.find('#comment').send_keys("\n\n")
        self.toolbar_button('#comment', 'img').click()
        select = Select(self.find(picker + ' select'))
        self.assertIn(filename, [option.text for option in select.options])
        select.select_by_visible_text('second.png')
        self.find(picker + ' button').click()
        self.assertIn('![second.png](<',
                      self.find('#comment').get_property('value'))
        tc.submit('submit')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        link = self.find('#changelog .comment a[href*="/attachment/ticket/"]')
        images = self.find_all('#changelog .comment img')
        self.assertIn('/attachment/ticket/%s/' % tid, link.get_attribute('href'))
        self.assertEqual(2, len(images))
        first_src = images[0].get_attribute('src')
        self.assertIn('/raw-attachment/ticket/%s/' % tid, first_src)
        self.assertTrue(images[1].get_attribute('src').endswith('/second.png'))

        tc.go('%s/ticket/%s?cnum_edit=1#comment:1' % (self._tester.url, tid))
        self.choose('edited_comment', 'markdown')
        self.wait_for_format('edited_comment', 'markdown')
        area = '#trac-comment-editor textarea'
        self.type_text(area, '')
        self.toolbar_button(area, 'img').click()
        Select(self.find(picker + ' select')).select_by_visible_text(filename)
        self.find(picker + ' button').click()
        self.assertIn('![](<', self.find(area).get_property('value'))
        tc.submit('edit_comment')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        updated = self.find_all('#changelog .comment img')
        self.assertEqual(1, len(updated))
        self.assertEqual(first_src, updated[0].get_attribute('src'))


class TestCommentKeyboardControls(FunctionalTestCaseSetup):
    def runTest(self):
        """Reach Reply and Edit from the comment heading without hovering."""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.common.keys import Keys

        tid = self._tester.create_ticket()
        self._tester.add_comment(tid, 'Keyboard comment controls')
        self._tester.go_to_ticket(tid)
        driver = b.driver
        # Start at the final link in the heading, without moving the pointer.
        driver.execute_script("""
            const header = document.getElementById('comment:1');
            const links = header.querySelectorAll('a[href]');
            links[links.length - 1].focus();
        """)
        for form in ('reply-to-comment-1', 'edit-comment-1'):
            driver.switch_to.active_element.send_keys(Keys.TAB)
            button = driver.find_element(By.CSS_SELECTOR,
                                         '#' + form + ' input[type=submit]')
            self.assertEqual(button, driver.switch_to.active_element, form)
            self.assertTrue(button.is_displayed(), form)


class TestTicketMarkdownEditComment(MarkdownEditorTestCase):
    def runTest(self):
        """Switch the format of an existing comment while editing it."""
        tid = self._tester.create_ticket()
        self._tester.go_to_ticket(tid)
        original = "'''bold''' and ''it''\n\n{{{\n#!python\nprint(1)\n}}}"
        tc.formvalue('propertyform', 'comment', original)
        tc.submit('submit')
        field = 'edited_comment'
        area = '#trac-comment-editor textarea'

        # switching only keeps the saved text and creates no history
        tc.go('%s/ticket/%s?cnum_edit=1#comment:1' % (self._tester.url, tid))
        self.assertEqual('wiki', self.format_of(field))
        self.choose(field, 'markdown')
        self.wait_for_format(field, 'markdown')
        self.assertTrue(self.toolbar_displayed(area))
        env = self._testenv.get_trac_environment()
        if get_pygments_renderer(env):
            code = "```python\nprint(1)\n```"
        else:
            # Without Pygments, preserve the Wiki processor for round-trips.
            code = "```trac-wiki\n{{{\n#!python\nprint(1)\n}}}\n```"
        self.assertEqual("**bold** and *it*\n\n" + code,
                         self.find(area).get_property('value').strip())
        self.choose(field, 'wiki')
        self.wait_for_format(field, 'wiki')
        self.assertEqual(original,
                         self.find(area).get_property('value').strip())
        self.choose(field, 'markdown')
        self.wait_for_format(field, 'markdown')
        tc.submit('edit_comment')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        self.assertFalse(self.find_all('#changelog .trac-lastedit'))

        # a change in Markdown
        tc.go('%s/ticket/%s?cnum_edit=1#comment:1' % (self._tester.url, tid))
        self.choose(field, 'markdown')
        self.wait_for_format(field, 'markdown')
        self.type_text(area, "## New text")
        self.select_text(area, 7, 11)
        self.toolbar_button(area, 'em').click()
        self.wait(lambda d: self.find_all(
            '#trac-comment-editor + .comment h2 em'))
        # unsupported text is refused and kept
        unsupported = "```\n```"
        self.type_text(area, unsupported)
        tc.submit('edit_comment')
        self.assertIn('Empty code blocks',
                      self.find('#trac-preview-warning').text)
        self.assertEqual('markdown', self.format_of(field))
        self.assertEqual(unsupported,
                         self.find(area).get_property('value').strip())
        tc.submit('cancel_comment')
        tc.url(r'.*/ticket/%s#comment:1$' % tid)
        self.assertFalse(self.find_all('#trac-comment-editor'))
        tc.go('%s/ticket/%s?cnum_edit=1#comment:1' % (self._tester.url, tid))
        self.assertEqual('markdown', self.format_of(field))
        self.assertIn("**bold** and *it*",
                      self.find(area).get_property('value'))
        self.type_text(area, "## New *text*")
        tc.submit('edit_comment')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        self.assertTrue(self.find_all('#changelog .comment h2 em'))
        self.assertTrue(self.find_all('#changelog .trac-lastedit'))


class TestTicketMarkdownDescription(MarkdownEditorTestCase):
    def runTest(self):
        """Save Wiki-only formatting after Markdown conversion is refused."""
        # a ticket from before Markdown, whose text can't be converted
        env = self._testenv.get_trac_environment()
        ticket = Ticket(env)
        original = "\n= Title =\n" + "> " * 21 + "quote\ntrailing spaces  "
        ticket.populate({'summary': 'Legacy', 'reporter': 'admin',
                         'description': original})
        tid = ticket.insert()
        self._tester.ticketcount += 1
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        field = 'field_description'
        area = '#field-description'
        # no equivalent in Markdown: the format stays
        self.choose(field, 'markdown')
        self.wait(lambda d: 'too many nested blocks' in self.error_text(field))
        self.assertEqual('wiki', self.format_of(field))
        # the ticket can still be commented without touching the description
        tc.formvalue('propertyform', 'comment', 'Thank you')
        tc.submit('submit')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        self.assertEqual(original, self.find(area).get_property('value'))
        self.assertFalse(self.find_all('#changelog .trac-field-description'))
        # Editing in Wiki keeps the formatting and whitespace.
        self.expand_modify_ticket()
        textarea = self.find(area)
        textarea.send_keys("\nmore")
        tc.submit('submit')
        tc.url(r'.*/ticket/%s#comment:2' % tid)
        self.assertEqual('wiki', self.format_of(field))
        self.assertEqual(original + "\nmore",
                         self.find(area).get_property('value'))


class TestTicketMarkdownRevertDescription(MarkdownEditorTestCase):
    def runTest(self):
        """Reverting a Markdown draft restores the saved Wiki and its mode."""
        env = self._testenv.get_trac_environment()
        original = "= Title =\n''original''"
        ticket = Ticket(env)
        ticket.populate({'summary': 'Revert description', 'reporter': 'admin',
                         'description': original})
        tid = ticket.insert()
        self._tester.ticketcount += 1
        self._tester.go_to_ticket(tid)
        self.expand_modify_ticket()
        field = 'field_description'
        area = '#field-description'
        self.choose(field, 'markdown')
        self.wait_for_format(field, 'markdown')
        unsupported = "```\n```"
        self.type_text(area, unsupported)
        self.wait(lambda d: 'Empty code blocks' in
                  self.find('#trac-preview-warning').text)
        self.assertFalse(self.find_all('#ticket .description .searchable'))
        self.assertEqual(unsupported,
                         self.find(area).get_property('value'))
        baseline = 'input[name="markdown_baseline_field_description"]'
        original_baseline = self.find(baseline).get_property('value')
        self.assertTrue(original_baseline)
        tc.submit('preview')
        self.assertFalse(self.find_all('#ticket .description .searchable'))
        self.assertEqual(unsupported,
                         self.find(area).get_property('value'))
        self.assertEqual('markdown', self.format_of(field))
        self.assertEqual(original_baseline,
                         self.find(baseline).get_property('value'))
        self.expand_modify_ticket()
        self.type_text(area, '# New title\n\n*changed*')
        self.wait(lambda d: self.find_all('#ticket .description .searchable'))
        revert = '#ticketchange button[name=revert_description]'
        self.wait(lambda d: self.find_all(revert))
        self.find(revert).click()
        self.wait_for_format(field, 'wiki')
        self.assertEqual(original, self.find(area).get_property('value'))
        self.assertTrue(self.toolbar_displayed(area))

        tc.formvalue('propertyform', 'comment', 'Keeping the description')
        tc.submit('submit')
        tc.url(r'.*/ticket/%s#comment:1' % tid)
        ticket = Ticket(env, tid)
        self.assertEqual(original, ticket['description'])
        self.assertNotIn('description', ticket.get_change(1)['fields'])


class TestTicketNoSummary(FunctionalTestCaseSetup):
    def runTest(self):
        """Creating a ticket without summary should fail"""
        self._tester.go_to_front()
        tc.follow('New Ticket')
        desc = random_sentence(5)
        tc.formvalue('propertyform', 'field-description', desc)
        tc.submit('submit')
        tc.find(desc)
        tc.find('Tickets must contain a summary.')
        tc.find('Create New Ticket')
        tc.find('ticket not yet created')


class TestTicketManipulator(FunctionalTestCaseSetup):
    def runTest(self):
        plugin_name = self.__class__.__name__
        env = self._testenv.get_trac_environment()
        env.config.set('components', plugin_name + '.*', 'enabled')
        env.config.save()
        create_file(os.path.join(env.plugins_dir, plugin_name + '.py'),
"""\
from trac.core import Component, implements
from trac.ticket.api import ITicketManipulator
from trac.util.html import tag
from trac.util.translation import tag_


class TicketManipulator(Component):
    implements(ITicketManipulator)

    def prepare_ticket(self, req, ticket, fields, actions):
        pass

    def validate_ticket(self, req, ticket):
        field = 'reporter'
        yield None, tag_("A ticket with the summary %(summary)s"
                         " already exists.",
                          summary=tag.em("Testing ticket manipulator"))
        yield field, tag_("The ticket %(field)s is %(status)s.",
                          field=tag.strong(field),
                          status=tag.em("invalid"))
""")
        self._testenv.restart()

        try:
            self._tester.go_to_front()
            tc.follow("New Ticket")
            tc.formvalue('propertyform', 'field-description',
                         "Testing ticket manipulator")
            tc.submit('submit')
            tc.url(self._tester.url + '/newticket#ticket', regexp=False)
            tc.find("The ticket field <strong>summary</strong> is invalid: "
                    "Tickets must contain a summary.")
            tc.find("The ticket field <strong>reporter</strong> is invalid: "
                    "The ticket <strong>reporter</strong> is "
                    "<em>invalid</em>.")
        finally:
            env.config.set('components', plugin_name + '.*', 'disabled')
            env.config.save()


class TestTicketAltFormats(FunctionalTestCaseSetup):
    def runTest(self):
        """Download ticket in alternative formats"""
        summary = random_sentence(5)
        summary_bytes = summary.encode('utf-8')
        self._tester.create_ticket(summary)
        for fmt in ('CSV', 'TSV', 'RSS Feed'):
            code, content = tc.download_link(fmt)
            self.assertEqual(200, code)
            if content.find(summary_bytes) < 0:
                url = tc.write_source(content)
                raise AssertionError('Summary missing from %s format in %s' %
                                     (fmt, url))


class TestTicketCSVFormat(FunctionalTestCaseSetup):
    def runTest(self):
        """Download ticket in CSV format"""
        self._tester.create_ticket()
        code, csv = tc.download_link('CSV')
        if not csv.startswith(b'\xef\xbb\xbfid,summary,'): # BOM
            raise AssertionError('Bad CSV format: %r' % csv)


class TestTicketTabFormat(FunctionalTestCaseSetup):
    def runTest(self):
        """Download ticket in Tab-delimited format"""
        self._tester.create_ticket()
        code, tab = tc.download_link('TSV')
        if not tab.startswith(b'\xef\xbb\xbfid\tsummary\t'): # BOM
            raise AssertionError('Bad tab delimited format: %r' % tab)


class TestTicketRSSFormat(FunctionalTestCaseSetup):
    def runTest(self):
        """Download ticket in RSS format"""
        summary = random_sentence(5)
        self._tester.create_ticket(summary)
        # Make a number of changes to exercise all of the RSS feed code
        tc.formvalue('propertyform', 'comment', random_sentence(3))
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'field-type', 'task')
        tc.formvalue('propertyform', 'field-description',
                     summary + '\n\n' + random_sentence(8))
        tc.formvalue('propertyform', 'field-keywords', 'key')
        tc.submit('submit')
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'field-keywords', '')
        tc.submit('submit')

        tc.find('RSS Feed')
        code, rss = tc.download_link('RSS Feed')
        if not rss.startswith(b'<?xml version="1.0"?>'):
            raise AssertionError('RSS Feed not valid feed')


class TestTicketSearch(FunctionalTestCaseSetup):
    def runTest(self):
        """Test ticket search"""
        summary = random_sentence(4)
        self._tester.create_ticket(summary)
        self._tester.go_to_front()
        tc.follow('Search')
        tc.formvalue('fullsearch', 'ticket', True)
        tc.formvalue('fullsearch', 'q', summary)
        tc.submit()
        tc.find('class="searchable">.*' + summary)
        tc.notfind('No matches found')


class TestNonTicketSearch(FunctionalTestCaseSetup):
    def runTest(self):
        """Test non-ticket search"""
        # Create a summary containing only unique words
        summary = ' '.join(random_word() + '_TestNonTicketSearch'
                           for i in range(5))
        self._tester.create_ticket(summary)
        self._tester.go_to_front()
        tc.follow('Search')
        tc.formvalue('fullsearch', 'ticket', False)
        tc.formvalue('fullsearch', 'q', summary)
        tc.submit()
        tc.notfind('class="searchable">' + summary)
        tc.find('No matches found')


class TestTicketWorkflowFields(FunctionalTestCaseSetup):
    def runTest(self):
        """Enable only the selected action's fields in both ticket forms."""
        ticket_id = self._tester.create_ticket()
        for path, heading in ((f'/ticket/{ticket_id}', '#propertyform .foldable'),
                              (f'/query?id={ticket_id}', '#batchmod_fieldset .foldable')):
            with self.subTest(path=path):
                tc.go(self._tester.url + path)
                tc.toggle_foldable(heading)
                owner = b.driver.find_element('id', 'action_reassign_reassign_owner')
                resolution = b.driver.find_element('id',
                                                   'action_resolve_resolve_resolution')
                self.assertFalse(owner.is_enabled())
                self.assertFalse(resolution.is_enabled())

                tc.click('#action_resolve')
                self.assertFalse(owner.is_enabled())
                self.assertTrue(resolution.is_enabled())

                tc.click('#action_reassign')
                self.assertTrue(owner.is_enabled())
                self.assertFalse(resolution.is_enabled())


class TestTicketHistory(FunctionalTestCaseSetup):
    def runTest(self):
        """Test ticket history"""
        summary = random_sentence(5)
        ticketid = self._tester.create_ticket(summary)
        comment = self._tester.add_comment(ticketid, "The original comment")
        self._tester.go_to_ticket(ticketid)
        tc.find(r'<a [^>]+>\bModify\b</a>')
        tc.find(r"\bAttach file\b")
        tc.find(r"\bAdd Comment\b")
        tc.find(r"\bModify Ticket\b")
        tc.find(r"\bPreview\b")
        tc.find(r"\bSubmit changes\b")
        url = b.get_url()

        tc.go(url + '?version=0')
        tc.find('at +<[^>]*>*Initial Version')
        tc.find(summary)
        tc.notfind(comment)
        tc.notfind(r'<a [^>]+>\bModify\b</a>')
        tc.notfind(r"\bAttach file\b")
        tc.notfind(r"\bAdd Comment\b")
        tc.notfind(r"\bModify Ticket\b")
        tc.notfind(r"\bPreview\b")
        tc.notfind(r"\bSubmit changes\b")

        tc.go(url + '?version=1')
        tc.find('at[ \n]+<[^>]*>*Version 1')
        tc.find(summary)
        tc.find(comment)
        tc.notfind(r'<a [^>]+>\bModify\b</a>')
        tc.notfind(r"\bAttach file\b")
        tc.notfind(r"\bAdd Comment\b")
        tc.notfind(r"\bModify Ticket\b")
        tc.notfind(r"\bPreview\b")
        tc.notfind(r"\bSubmit changes\b")

        tc.go(url + '?cnum_edit=1')
        revised_comment = "The edited comment."
        tc.formvalue('trac-comment-editor', 'edited_comment', revised_comment)
        tc.submit("Submit changes")

        # View comment versions.
        self._tester.go_to_ticket(ticketid)
        tc.follow(r"\bprevious\b")
        tc.url(url + '?cnum_hist=1&cversion=0#comment:1', regexp=False)
        tc.find(r"[^\"]%s[^\"]" % comment)
        tc.notfind(r"[^\"]%s[^\"]" % revised_comment)
        tc.follow(r"\bnext\b")
        tc.notfind(r"[^\"]%s[^\"]" % comment)
        tc.find(r"[^\"]%s[^\"]" % revised_comment)
        tc.url(url + '?cnum_hist=1&cversion=1#comment:1', regexp=False)

        # View comment diff.
        tc.follow(r'^/ticket/%s\?action=comment-diff&cnum=1&version=1$' %
                  ticketid)
        tc.notfind(r"\bComment:\b")
        tc.find(r"\bChanges between\b")
        tc.url(url + '?action=comment-diff&cnum=1&version=1', regexp=False)

        # View ticket comment history.
        tc.follow(r"\bTicket Comment History\b")
        tc.notfind(r'<th class="comment">Comment</th>')
        tc.find(r'\bChange History for '
                r'<a href="/ticket/\d+#comment:1">Ticket #\d+, comment 1</a>')


class TestTicketHistoryDiff(FunctionalTestCaseSetup):
    def runTest(self):
        """Test ticket history (diff)"""
        self._tester.create_ticket()
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'field_description', random_sentence(6))
        tc.submit('submit')
        tc.find('Description:</th>[ \n]+<td>[ \n]+'
                'modified \\(<[^>]*>diff', 's')
        tc.follow('diff')
        tc.find('Changes\\s*between\\s*<[^>]*>Initial Version<[^>]*>\\s*and'
                '\\s*<[^>]*>Version 1<[^>]*>\\s*of\\s*<[^>]*>Ticket #' , 's')


class TestTicketHistoryInvalidCommentVersion(FunctionalTestCaseSetup):
    def runTest(self):
        """Viewing an invalid comment version does not raise a KeyError
        or AttributeError. Regression test for
        https://trac.edgewall.org/ticket/12060 and
        https://trac.edgewall.org/ticket/12277.
        """
        tkt = self._tester.create_ticket()
        self._tester.add_comment(tkt, "the comment")
        tc.click('[href="#comment:1"]')
        tc.move_to('[id="comment:1"]')
        tc.submit(formname='edit-comment-1')
        tc.formvalue('trac-comment-editor', 'edited_comment',
                     "the revised comment")
        tc.submit('edit_comment')

        for cversion in ('1', '2', 'A'):
            tc.go(self._tester.url + '/ticket/%s?cversion=%s&cnum_hist=1'
                  % (tkt, cversion))
            tc.notfind(internal_error)
            tc.find("the revised comment")
            tc.find("Last edited")
        for cversion in ('0', '-1'):
            tc.go(self._tester.url + '/ticket/%s?cversion=%s&cnum_hist=1'
                  % (tkt, cversion))
            tc.notfind(internal_error)
            tc.find("the comment")
            tc.find("Version 0")


class TestTicketQueryLinks(FunctionalTestCaseSetup):
    @tc.javascript_disabled
    def runTest(self):
        """Test ticket query links"""
        count = 3
        ticket_ids = [self._tester.create_ticket('TestTicketQueryLinks%s' % i)
                      for i in range(count)]
        self._tester.go_to_query()
        # We don't have the luxury of javascript, so this is a multi-step
        # process
        tc.formvalue('query', 'add_filter_0', 'summary')
        tc.submit('add_0')
        tc.formvalue('query', '0_owner', 'nothing')
        tc.submit('rm_filter_0_owner_0')
        tc.formvalue('query', '0_summary', 'TestTicketQueryLinks')
        tc.submit('update')
        query_url = b.get_url()
        tc.find(r'\(%d matches\)' % count)
        for i in range(count):
            tc.find('TestTicketQueryLinks%s' % i)

        tc.follow('TestTicketQueryLinks0')
        tc.find('class="missing">&larr; Previous Ticket')
        tc.find('title="Ticket #%s">Next Ticket' % ticket_ids[1])
        tc.follow('Back to Query')
        tc.url(query_url, regexp=False)

        tc.follow('TestTicketQueryLinks1')
        tc.find('title="Ticket #%s">Previous Ticket' % ticket_ids[0])
        tc.find('title="Ticket #%s">Next Ticket' % ticket_ids[2])
        tc.follow('Next Ticket')

        tc.find('title="Ticket #%s">Previous Ticket' % ticket_ids[1])
        tc.find('class="missing">Next Ticket &rarr;')


class TestTicketQueryLinksQueryModuleDisabled(FunctionalTestCaseSetup):
    def runTest(self):
        """Ticket query links should not be present when the QueryModule
        is disabled."""
        def enable_query_module(enable):
            self._tester.go_to_admin('Plugins')
            tc.toggle_foldable('#trac-plugin-Trac.collapsed .foldable')
            tc.formvalue('edit-plugin-trac', 'enable',
                         '%strac.ticket.query.QueryModule'
                         % ('+' if enable else '-'))
            tc.submit(formname='edit-plugin-trac')
            tc.find("The following component has been %s:"
                    r".*QueryModule.*\(trac\.ticket\.query\.\*\)"
                    % ("enabled" if enable else "disabled"))
        props = {'cc': 'user1, user2',
                 'component': 'component1',
                 'keywords': 'kw1, kw2',
                 'milestone': 'milestone1',
                 'owner': 'user',
                 'priority': 'major',
                 'reporter': 'admin',
                 'version': '2.0'}
        tid = self._tester.create_ticket(info=props)
        milestone_cell = \
            r'<td headers="h_milestone">\s*' \
            r'<a class="milestone" href="/milestone/%(milestone)s" ' \
            r'title=".*">\s*%(milestone)s\s*</a>\s*</td>'\
            % {'milestone': props['milestone']}
        try:
            for field, value in props.items():
                if field != 'milestone':
                    links = r', '.join(r'<a[^>]+href="/query.*>%s</a>'
                                       % v.strip() for v in value.split(','))
                    tc.find(r'<td( class="searchable")? headers="h_%s">'
                            r'\s*%s\s*</td>' % (field, links))
                else:
                    tc.find(milestone_cell)
            enable_query_module(False)
            self._tester.go_to_ticket(tid)
            for field, value in props.items():
                if field != 'milestone':
                    tc.find(r'<td( class="searchable")? headers="h_%s">'
                            r'\s*%s\s*</td>' % (field, value))
                else:
                    tc.find(milestone_cell)
        finally:
            enable_query_module(True)


class TestTableSelectAll(FunctionalTestCaseSetup):
    def runTest(self):
        """Keep selection controls in sync in admin lists and grouped queries."""
        driver = b.driver
        self._testenv.add_component()
        self._testenv.add_component()
        self._tester.go_to_url('/admin/ticket/components')
        select_all = driver.find_element('css selector',
                                         '#complist [name=toggle_group]')
        items = driver.find_elements('css selector', '#complist [name=sel]')
        remove = driver.find_element('css selector',
                                     '#component_table [name=remove]')
        self.assertFalse(remove.is_enabled())
        select_all.click()
        self.assertTrue(all(item.is_selected() for item in items))
        self.assertTrue(remove.is_enabled())
        items[0].click()
        self.assertFalse(select_all.is_selected())
        self.assertTrue(select_all.get_property('indeterminate'))
        select_all.click()
        select_all.click()
        self.assertFalse(any(item.is_selected() for item in items))
        self.assertFalse(remove.is_enabled())

        ids = [self._tester.create_ticket(info={'priority': priority})
               for priority in ('major', 'major', 'minor')]
        tc.go(self._tester.url + '/query?id=%s&group=priority'
              % ','.join(map(str, ids)))
        toggles = driver.find_elements('css selector', '[name=toggle_group]')
        groups = driver.find_elements('css selector', 'tbody.trac-query-results')
        self.assertEqual(2, len(toggles))
        self.assertEqual(2, len(groups))
        items_by_group = [group.find_elements('name', 'selected_ticket')
                          for group in groups]
        self.assertEqual([1, 2], sorted(map(len, items_by_group)))
        submit = driver.find_element('id', 'batchmod_submit')
        self.assertFalse(submit.is_enabled())
        for index, toggle in enumerate(toggles):
            with self.subTest(group=index):
                toggle.click()
                self.assertTrue(all(item.is_selected()
                                    for item in items_by_group[index]))
                self.assertFalse(any(item.is_selected()
                                     for item in items_by_group[1 - index]))
                self.assertTrue(submit.is_enabled())
                toggle.click()
                self.assertFalse(submit.is_enabled())


class TestTicketQueryNarrowFilters(FunctionalTestCaseSetup):
    def runTest(self):
        """Filters fit a narrow viewport, including dynamically added rows."""
        driver = b.driver
        window = driver.get_window_size()
        try:
            driver.set_window_size(520, 850)
            tc.go(self._tester.url + '/query?summary=~FilterLayout'
                  '&time=2025-01-01..2025-12-31&col=id&col=summary')
            self.check_controls(3)
            driver.execute_script("""
                const add = document.getElementById('add_filter_0');
                add.value = 'keywords';
                add.dispatchEvent(new Event('change', {bubbles: true}));
            """)
            self.check_controls(4)
        finally:
            driver.set_window_size(window['width'], window['height'])

    def check_controls(self, text_count):
        viewport, right, fields, outside = b.driver.execute_script("""
            const box = document.getElementById('filters');
            const bounds = box.getBoundingClientRect();
            const controls = box.querySelectorAll('input[type=text], select');
            const outside = Array.from(controls).filter(el => {
                const rect = el.getBoundingClientRect();
                return !rect.width || rect.left < bounds.left - 1 ||
                       rect.right > bounds.right + 1;
            });
            return [document.documentElement.clientWidth, bounds.right,
                    box.querySelectorAll('input[type=text]').length,
                    outside.map(el => el.name)];
        """)
        self.assertLessEqual(right, viewport + 1)
        self.assertEqual(text_count, fields)
        self.assertEqual([], outside)


class TestTicketQueryDatePicker(FunctionalTestCaseSetup):
    def runTest(self):
        """Date-only picker attaches to both bounds of a new date filter."""
        tc.go(self._tester.url + '/query?summary=~DatePicker')
        driver = b.driver
        driver.execute_script("""
            const add = document.getElementById('add_filter_0');
            add.value = 'time';
            add.dispatchEvent(new Event('change', {bubbles: true}));
        """)
        start = driver.find_element('name', '0_time')
        end = driver.find_element('name', 'end:0_time')
        calendar = '.flatpickr-calendar.open'
        tc.wait_for('visibility_of_element_located', calendar)
        self.assertFalse(driver.find_elements('css selector',
                                              calendar + ' .flatpickr-time'))
        tc.click(calendar + ' .flatpickr-day.today')
        date = start.get_property('value')
        self.assertTrue(date)
        self.assertEqual('', end.get_property('value'))

        end.click()
        tc.click(calendar + ' .flatpickr-day.today')
        self.assertEqual(date, end.get_property('value'))


class TestTicketQueryOrClause(FunctionalTestCaseSetup):
    @tc.javascript_disabled
    def runTest(self):
        """Test ticket query with an or clauses"""
        count = 3
        [self._tester.create_ticket(summary='TestTicketQueryOrClause%s' % i,
                                    info={'keywords': str(i)})
         for i in range(count)]
        self._tester.go_to_query()
        tc.formvalue('query', '0_owner', '')
        tc.submit('rm_filter_0_owner_0')
        tc.formvalue('query', 'add_filter_0', 'summary')
        tc.submit('add_0')
        tc.formvalue('query', '0_summary', 'TestTicketQueryOrClause1')
        tc.formvalue('query', 'add_clause_1', 'keywords')
        tc.submit('add_1')
        tc.formvalue('query', '1_keywords', '2')
        tc.submit('update')
        tc.notfind('TestTicketQueryOrClause0')
        for i in (1, 2):
            tc.find('TestTicketQueryOrClause%s' % i)


class TestTicketQueryOrClauseScript(FunctionalTestCaseSetup):
    def runTest(self):
        """Add, submit and remove or clauses with JavaScript."""
        summary = 'QueryOrClauseScript'
        for i in range(3):
            self._tester.create_ticket(summary=summary + str(i),
                                       info={'keywords': 'orclause%d' % i})
        url = self._tester.url + '/query?summary=%s1&col=id&col=summary'
        tc.go(url % summary)
        self.assertEqual([['0_summary']], self.get_clauses())
        self.select('add_clause', 'keywords')
        self.assertEqual([['0_summary'], ['1_keywords']], self.get_clauses())
        self.assertEqual('1_keywords',
                         b.driver.switch_to.active_element.get_attribute(
                             'name'))
        b.driver.switch_to.active_element.send_keys('orclause2')
        tc.submit('update', formname='query')
        self.check_result(summary, [1, 2])
        self.assertEqual([['0_summary'], ['1_keywords']], self.get_clauses())

        # Clauses restored by the server can be extended and removed too.
        self.select('add_clause', 'type')
        self.select('add_filter_2', 'summary')
        self.assertEqual([['0_summary'], ['1_keywords'],
                          ['2_summary', '2_type']], self.get_clauses())
        self.remove('2_type')
        self.remove('2_summary')
        self.assertEqual([['0_summary'], ['1_keywords']], self.get_clauses())
        self.select('add_clause', 'keywords')
        b.driver.switch_to.active_element.send_keys('orclause0')
        self.remove('0_summary')
        # The number of a removed clause isn't used again.
        self.assertEqual([['1_keywords'], ['3_keywords']], self.get_clauses())
        tc.submit('update', formname='query')
        self.check_result(summary, [0, 2])
        self.assertEqual([['0_keywords'], ['1_keywords']], self.get_clauses())

        # Without any filter there is nothing to combine with.
        self.remove('1_keywords')
        self.remove('0_keywords')
        self.assertFalse(b.driver.find_element('id', 'add_clause')
                                 .is_enabled())
        self.select('add_filter_0', 'summary')
        self.assertTrue(b.driver.find_element('id', 'add_clause')
                                .is_enabled())

    def select(self, id_, field):
        driver = b.driver
        driver.find_element('css selector', '#%s option[value="%s"]'
                                            % (id_, field)).click()

    def remove(self, name):
        b.driver.execute_script("""
            document.querySelector(`#filters [name="${arguments[0]}"]`)
                    .closest('tr').querySelector('input[type=button]').click();
        """, name)

    def get_clauses(self):
        """Return the names of the filters of each visible clause."""
        return b.driver.execute_script("""
            return Array.from(
                document.querySelectorAll('#filters table.trac-clause'),
                table => Array.from(new Set(Array.from(
                    table.querySelectorAll('td.filter [name]'),
                    input => input.name))));
        """)

    def check_result(self, summary, expected):
        rows = b.driver.find_elements('css selector',
                                      'table.tickets td.summary')
        self.assertEqual(['%s%d' % (summary, i) for i in expected],
                         sorted(row.text for row in rows))


class TestTicketLongPropertyLabels(FunctionalTestCaseSetup):
    def runTest(self):
        """Long field labels fit their cells in the editor and preview."""
        config = self._testenv.get_trac_environment().config
        try:
            config.set('ticket-custom', 'contactprimary', 'text')
            config.set('ticket-custom', 'contactprimary.label',
                       'CustomerNotificationContactPrimary')
            config.save()
            self._tester.go_to_ticket()
            tc.formvalue('propertyform', 'field-summary', 'Contact details')
            tc.formvalue('propertyform', 'field-contactprimary', 'Primary')
            tc.submit('preview')
            for selector in ('label[for="field-contactprimary"]',
                             '#h_contactprimary'):
                with self.subTest(selector=selector):
                    width, content = b.driver.execute_script("""
                        const field = document.querySelector(arguments[0]);
                        const cell = field.closest('th');
                        return [cell.clientWidth, cell.scrollWidth];
                    """, selector)
                    self.assertGreater(width, 0)
                    self.assertLessEqual(content, width + 1)
        finally:
            config.remove('ticket-custom', 'contactprimary')
            config.remove('ticket-custom', 'contactprimary.label')
            config.save()


class TestTicketCustomFieldTextNoFormat(FunctionalTestCaseSetup):
    def runTest(self):
        """Test custom text field with no format explicitly specified.
        Its contents should be rendered as plain text.
        """
        env = self._testenv.get_trac_environment()
        env.config.set('ticket-custom', 'newfield', 'text')
        env.config.set('ticket-custom', 'newfield.label',
                       'Another Custom Field')
        env.config.set('ticket-custom', 'newfield.format', '')
        env.config.save()

        val = "%s %s" % (random_unique_camel(), random_word())
        self._tester.create_ticket(info={'newfield': val})
        tc.find(r'<td headers="h_newfield">\s*%s\s*</td>' % val)


class TestTicketCustomFieldTextAreaNoFormat(FunctionalTestCaseSetup):
    def runTest(self):
        """Test custom textarea field with no format explicitly specified,
        its contents should be rendered as plain text.
        """
        env = self._testenv.get_trac_environment()
        env.config.set('ticket-custom', 'newfield', 'textarea')
        env.config.set('ticket-custom', 'newfield.label',
                       'Another Custom Field')
        env.config.set('ticket-custom', 'newfield.format', '')
        env.config.save()

        val = "%s %s" % (random_unique_camel(), random_word())
        self._tester.create_ticket(info={'newfield': val})
        tc.find(r'<td colspan="3" headers="h_newfield">\s*%s\s*</td>' % val)


class TestTicketCustomFieldTextWikiFormat(FunctionalTestCaseSetup):
    def runTest(self):
        """Test custom text field with `wiki` format.
        Its contents should through the wiki engine, wiki-links and all.
        Feature added in https://trac.edgewall.org/ticket/1791
        """
        env = self._testenv.get_trac_environment()
        env.config.set('ticket-custom', 'newfield', 'text')
        env.config.set('ticket-custom', 'newfield.label',
                       'Another Custom Field')
        env.config.set('ticket-custom', 'newfield.format', 'wiki')
        env.config.save()

        word1 = random_unique_camel()
        word2 = random_word()
        val = "%s %s" % (word1, word2)
        self._tester.create_ticket(info={'newfield': val})
        wiki = r'<a [^>]*>%s\??</a> %s' % (word1, word2)
        tc.find(r'<td headers="h_newfield">\s*%s\s*</td>' % wiki)


class TestTicketCustomFieldTextAreaWikiFormat(FunctionalTestCaseSetup):
    def runTest(self):
        """Test custom textarea field with no format explicitly specified,
        its contents should be rendered as plain text.
        """
        env = self._testenv.get_trac_environment()
        env.config.set('ticket-custom', 'newfield', 'textarea')
        env.config.set('ticket-custom', 'newfield.label',
                       'Another Custom Field')
        env.config.set('ticket-custom', 'newfield.format', 'wiki')
        env.config.save()

        word1 = random_unique_camel()
        word2 = random_word()
        val = "%s %s" % (word1, word2)
        self._tester.create_ticket(info={'newfield': val})
        wiki = r'<p>\s*<a [^>]*>%s\??</a> %s<br />\s*</p>' % (word1, word2)
        tc.find(r'<td colspan="3" headers="h_newfield">\s*%s\s*</td>' % wiki)


class TestTicketCustomFieldTextReferenceFormat(FunctionalTestCaseSetup):
    def runTest(self):
        """Test custom text field with `reference` format.
        Its contents are treated as a single value
        and are rendered as an auto-query link.
        Feature added in https://trac.edgewall.org/ticket/10643
        """
        env = self._testenv.get_trac_environment()
        env.config.set('ticket-custom', 'newfield', 'text')
        env.config.set('ticket-custom', 'newfield.label',
                       'Another Custom Field')
        env.config.set('ticket-custom', 'newfield.format', 'reference')
        env.config.save()

        word1 = random_unique_camel()
        word2 = random_word()
        val = "%s %s" % (word1, word2)
        self._tester.create_ticket(info={'newfield': val})
        query = r'newfield=%s\+%s&amp;status=!closed' % (word1, word2)
        querylink = r'<a href="/query\?%s">%s</a>' % (query, val)
        tc.find(r'<td headers="h_newfield">\s*%s\s*</td>' % querylink)


class TestTicketCustomFieldTextListFormat(FunctionalTestCaseSetup):
    def runTest(self):
        """Test custom text field with `list` format.
        Its contents are treated as a space-separated list of values
        and are rendered as separate auto-query links per word.
        Feature added in https://trac.edgewall.org/ticket/10643
        """
        env = self._testenv.get_trac_environment()
        env.config.set('ticket-custom', 'newfield', 'text')
        env.config.set('ticket-custom', 'newfield.label',
                       'Another Custom Field')
        env.config.set('ticket-custom', 'newfield.format', 'list')
        env.config.save()

        word1 = random_unique_camel()
        word2 = random_word()
        val = "%s %s" % (word1, word2)
        self._tester.create_ticket(info={'newfield': val})
        query1 = 'newfield=~%s&amp;status=!closed' % word1
        query2 = 'newfield=~%s&amp;status=!closed' % word2
        querylink1 = r'<a href="/query\?%s">%s</a>' % (query1, word1)
        querylink2 = r'<a href="/query\?%s">%s</a>' % (query2, word2)
        querylinks = '%s %s' % (querylink1, querylink2)
        tc.find(r'<td headers="h_newfield">\s*%s\s*</td>' % querylinks)


class RegressionTestTicket10828(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/10828
        Rendered property changes should be described as lists of added and
        removed items, even in the presence of comma and semicolon separators.
        """
        env = self._testenv.get_trac_environment()
        env.config.set('ticket-custom', 'newfield', 'text')
        env.config.set('ticket-custom', 'newfield.label',
                       'A Custom Field')
        env.config.set('ticket-custom', 'newfield.format', 'list')
        env.config.save()

        self._tester.create_ticket()

        word1 = random_unique_camel()
        word2 = random_word()
        val = "%s %s" % (word1, word2)
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'field-newfield', val)
        tc.submit('submit')
        tc.find('%s %s added' % (word1, word2))

        word3 = random_unique_camel()
        word4 = random_unique_camel()
        val = "%s,  %s; %s" % (word2, word3, word4)
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'field-newfield', val)
        tc.submit('submit')
        tc.find('%s %s added; %s removed' % (word3, word4, word1))

        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'field-newfield', '')
        tc.submit('submit')
        tc.find('%s %s %s removed' % (word2, word3, word4))

        val = "%s %s,%s" % (word1, word2, word3)
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'field-newfield', val)
        tc.submit('submit')
        tc.find('%s %s %s added' % (word1, word2, word3))
        query1 = 'newfield=~%s&amp;status=!closed' % word1
        query2 = 'newfield=~%s&amp;status=!closed' % word2
        query3 = 'newfield=~%s&amp;status=!closed' % word3
        querylink1 = r'<a href="/query\?%s">%s</a>' % (query1, word1)
        querylink2 = r'<a href="/query\?%s">%s</a>' % (query2, word2)
        querylink3 = r'<a href="/query\?%s">%s</a>' % (query3, word3)
        querylinks = '%s %s, %s' % (querylink1, querylink2, querylink3)
        tc.find(r'<td headers="h_newfield">\s*%s\s*</td>' % querylinks)


class TestTicketTimeline(FunctionalTestCaseSetup):
    def runTest(self):
        """Test ticket details on timeline"""
        env = self._testenv.get_trac_environment()
        env.config.set('timeline', 'ticket_show_details', 'yes')
        env.config.save()
        summary = random_sentence(5)
        ticketid = self._tester.create_ticket(summary)
        self._tester.add_comment(ticketid)

        self._tester.go_to_timeline()
        tc.formvalue('prefs', 'ticket', True)
        tc.submit(formname='prefs')
        tc.find('Ticket.*#%s.*created' % ticketid)
        tc.formvalue('prefs', 'ticket_details', True)
        tc.submit(formname='prefs')
        htmltags = '(<[^>]*>)*'
        tc.find('Ticket ' + htmltags + '#' + str(ticketid) + htmltags +
                ' \\(' + summary.split()[0] +
                ' [^\\)]+\\) updated\\s+by\\s+' + htmltags + 'admin', 's')


class TestNewReport(FunctionalTestCaseSetup):
    def runTest(self):
        """Create a new report"""
        env = self._testenv.get_trac_environment()
        schema = env.config.get('trac', 'database').split(':', 1)[0]
        if schema == 'sqlite':
            delta_days = "julianday('now') - " \
                         "julianday(changetime / 1000000, 'unixepoch')"
        elif schema == 'postgres':
            delta_days = \
                "(date_part('epoch', now()) - changetime / 1000000) / 86400"
        elif schema == 'mysql':
            delta_days = "(unix_timestamp() - changetime / 1000000) / 86400"
        else:
            raise AssertionError(repr(schema))
        self._tester.create_report(
            'Closed tickets, modified in the past 7 days by owner.', """
              SELECT DISTINCT p.value AS __color__,
               id AS ticket,
               summary, component, milestone, t.type AS type,
               reporter, time AS created,
               changetime AS modified, t.description AS _description,
               priority,
               round({delta_days}) as days,
               resolution,
               owner as __group__
              FROM ticket t
              LEFT JOIN enum p ON p.name = t.priority AND
                                  p.type = 'priority'
              WHERE {delta_days} < 7
               AND status = 'closed'
              ORDER BY __group__, changetime, p.value
            """.format(delta_days=delta_days),
            'List of all tickets that are closed, and have been modified in'
            ' the past 7 days, grouped by owner.\n\n(So they have probably'
            ' been closed this week.)')


class TestReportRealmDecoration(FunctionalTestCaseSetup):
    def runTest(self):
        """Realm/id decoration in report"""
        self._tester.create_report(
            'Realm/id decoration', textwrap.dedent("""\
            SELECT NULL AS _realm,
             NULL AS id,
             NULL AS _parent_realm,
             NULL AS _parent_id
            UNION ALL SELECT 'ticket', '42', NULL, NULL
            UNION ALL SELECT 'report', '42', NULL, NULL
            UNION ALL SELECT 'milestone', '42', NULL, NULL
            UNION ALL SELECT 'wiki', 'WikiStart', NULL, NULL
            UNION ALL SELECT 'changeset', '42/trunk', NULL, NULL
            UNION ALL SELECT 'changeset', '42/trunk', 'repository', 'repo'
            UNION ALL SELECT 'changeset', '43/tags', 'repository', ''
            UNION ALL SELECT 'attachment', 'file.ext', 'ticket', '42'
            UNION ALL SELECT 'attachment', 'file.ext', 'milestone', '42'
            UNION ALL SELECT 'attachment', 'file.ext', 'wiki', 'WikiStart'
            """), '')
        tc.find('<a title="View ticket"[ \n]+'
                'href="[^"]*?/ticket/42">#42</a>')
        tc.find('<a title="View report"[ \n]+'
                'href="[^"]*?/report/42">report:42</a>')
        tc.find('<a title="View milestone"[ \n]+'
                'href="[^"]*?/milestone/42">42</a>')
        tc.find('<a title="View wiki"[ \n]+'
                'href="[^"]*?/wiki/WikiStart">'
                'WikiStart</a>')
        tc.find('<a title="View changeset"[ \n]+'
                'href="[^"]*?/changeset/42/trunk">'
                'Changeset 42/trunk</a>')
        tc.find('<a title="View changeset"[ \n]+'
                'href="[^"]*?/changeset/42/trunk/repo">'
                'Changeset 42/trunk in repo</a>')
        tc.find('<a title="View changeset"[ \n]+'
                'href="[^"]*?/changeset/43/tags">'
                'Changeset 43/tags</a>')
        tc.find('<a title="View attachment"[ \n]+'
                'href="[^"]*?/attachment/ticket/42/file[.]ext">'
                'file[.]ext [(]Ticket #42[)]</a>')
        tc.find('<a title="View attachment"[ \n]+'
                'href="[^"]*?/attachment/milestone/42/file[.]ext">'
                'file[.]ext [(]Milestone 42[)]</a>')
        tc.find('<a title="View attachment"[ \n]+'
                'href="[^"]*?/attachment/wiki/WikiStart/file[.]ext">'
                'file[.]ext [(]WikiStart[)]</a>')


class TestReportDynamicVariables(FunctionalTestCaseSetup):
    def runTest(self):
        """Generate a report with dynamic variables in title, summary
        and SQL"""
        summary = random_sentence(3)
        fields = {'component': 'component1'}
        ticket_id = self._tester.create_ticket(summary, fields)
        fields2 = {'component': 'component2'}
        ticket_id2 = self._tester.create_ticket(summary, fields2)
        reportnum = self._tester.create_report(
           "$USER's tickets for component $COMPONENT",
           """-- COMPONENT = component2
              SELECT DISTINCT
               t.id AS ticket, summary, component, version, milestone,
               t.type AS type, priority, t.time AS created,
               t.changetime AS _changetime, summary AS _description,
               reporter AS _reporter
              FROM ticket t
              LEFT JOIN enum p ON p.name = t.priority AND p.type = 'priority'
              LEFT JOIN ticket_change tc ON tc.ticket = t.id AND tc.author = $USER
               AND tc.field = 'comment'
              WHERE t.status <> 'closed'
               AND component = $COMPONENT
               AND (owner = $USER OR reporter = $USER OR author = $USER)
            """,
           "Tickets assigned to $USER for component $COMPONENT"
        )
        self._tester.go_to_report(reportnum, fields)
        tc.find("admin&#39;s tickets for component component1")
        tc.find("Tickets assigned to admin for component component1")
        tc.find('<a title="View ticket"[ \n]+href="/ticket/%s">%s</a>' %
                (ticket_id, summary))
        # Testing default parameter
        self._tester.go_to_report(reportnum)
        tc.find("admin&#39;s tickets for component component2")
        tc.find("Tickets assigned to admin for component component2")
        tc.find('<a title="View ticket"[ \n]+href="/ticket/%s">%s</a>' %
                (ticket_id2, summary))


class TestTicketTablesNarrowLayout(FunctionalTestCaseSetup):
    def runTest(self):
        """Wide ticket results scroll without widening the page."""
        summary = 'WideTicketResult' * 10
        self._tester.create_ticket(summary)
        driver = b.driver
        size = driver.get_window_size()
        try:
            driver.set_window_size(520, 850)
            query = '/query?status=new&col=id&col=summary'
            for path in (query, '/report/1'):
                with self.subTest(path=path):
                    tc.go(self._tester.url + path)
                    dimensions = driver.execute_script(
                        """
                        const table = document.querySelector('table.tickets');
                        const box = table.parentElement;
                        box.focus();
                        box.scrollLeft = box.scrollWidth;
                        return [document.documentElement.clientWidth,
                                document.documentElement.scrollWidth,
                                box.clientWidth, box.scrollWidth,
                                box.scrollLeft,
                                document.activeElement === box];
                        """)
                    viewport, page, box, content, scrolled, focused = dimensions
                    self.assertLessEqual(page, viewport + 1, dimensions)
                    self.assertLess(box, content, dimensions)
                    self.assertGreater(scrolled, 0, dimensions)
                    self.assertTrue(focused, dimensions)
        finally:
            driver.set_window_size(size['width'], size['height'])


class TestReportSorting(FunctionalTestCaseSetup):
    def runTest(self):
        """Test sorting of report.
        """
        tid = (self._tester.create_ticket(),
               self._tester.create_ticket())
        sort_href_desc = r'href="/report/1\?sort=ticket"'
        sort_href_asc = r'href="/report/1\?asc=1&amp;sort=ticket"'
        sort_text = r'(?<!New )\bTicket\b'

        def find_table_entries(tid):
            tc.find('<a [^>]+ href="/ticket/%d">'
                    '(?:(?!</tbody>).)+'
                    '<a [^>]+ href="/ticket/%d">' % tid, 's')

        self._tester.go_to_report(1)
        tc.find(sort_href_asc)
        find_table_entries(tid)
        tc.follow(sort_text)  # Sort ascending
        tc.find(sort_href_desc)
        find_table_entries(tid)
        tc.follow(sort_text)  # Sort descending
        tc.find(sort_href_asc)
        find_table_entries(tuple(reversed(tid)))
        # Submitting preferences preserves both the sort and the explicit
        # page size; subsequent sort links must preserve that size too.
        tc.find(r'href="/report/1\?asc=1&amp;sort=summary"')
        tc.follow(r'\bSummary\b')
        tc.find(r'href="/report/1\?sort=summary"')
        tc.formvalue('trac-report-prefs', 'max', '17')
        tc.submit(formname='trac-report-prefs')
        tc.find(r'href="/report/1\?max=17&amp;sort=summary"')
        tc.follow(r'\bSummary\b')
        tc.find(r'href="/report/1\?asc=1&amp;max=17&amp;sort=summary"')
        tc.submit(formname='trac-report-prefs')
        tc.find(r'href="/report/1\?asc=1&amp;max=17&amp;sort=summary"')


class TestMilestone(FunctionalTestCaseSetup):
    def runTest(self):
        """Create a milestone."""
        self._tester.go_to_roadmap()
        tc.submit(formname='add')
        tc.url(self._tester.url + '/milestone?action=new', regexp=False)
        name = random_unique_camel()
        due = format_datetime(datetime_now(tz=utc) + timedelta(hours=1),
                              tzinfo=localtz, locale=locale_en)
        tc.formvalue('edit', 'name', name)
        tc.formvalue('edit', 'due', True)
        tc.formvalue('edit', 'duedate', due)
        tc.notfind("Retarget associated open tickets to milestone:")
        tc.submit('add')
        tc.url(self._tester.url + '/milestone/' + name, regexp=False)
        tc.find(r'<h1>Milestone %s</h1>' % name)
        tc.find(due)
        self._tester.create_ticket(info={'milestone': name})
        tc.find('<a class="milestone" href="/milestone/%(name)s" '
                'title="Due in .+ (.+)">%(name)s</a>'
                % {'name': name})


class TestCompactRoadmap(FunctionalTestCaseSetup):
    def runTest(self):
        """Keep roadmap summaries dense without losing links or filters."""
        env = self._testenv.get_trac_environment()
        now = datetime_now(utc)
        name = random_unique_camel()
        upcoming, overdue, undated, completed = [
            name + suffix for suffix in ('Upcoming', '過去' * 24,
                                         'Undated', 'Completed')
        ]
        for title, due, done in (
            (upcoming, now + timedelta(days=2), None),
            (overdue, now - timedelta(days=2), None),
            (undated, None, None),
            (completed, None, now - timedelta(days=1)),
        ):
            milestone = Milestone(env)
            milestone.name = title
            milestone.due = due
            milestone.completed = done
            if title == upcoming:
                milestone.description = '\n\n'.join(
                    ['Roadmap description with WikiStart'] * 12)
            milestone.insert()
            self.addCleanup(milestone.delete)
        self._tester.create_ticket(info={'milestone': upcoming})
        closed_id = self._tester.create_ticket(info={'milestone': upcoming})
        closed = Ticket(env, closed_id)
        closed['status'] = 'closed'
        closed['resolution'] = 'fixed'
        closed.save_changes('admin', '')
        # Retain the sequential ticket IDs used by later functional cases.
        self.addCleanup(Milestone(env, upcoming).move_tickets, '', 'admin')

        driver = b.driver
        window = driver.get_window_size()
        try:
            driver.set_window_size(1280, 900)
            self._tester.go_to_roadmap()

            def row(title):
                return driver.find_element(
                    'xpath', '//div[contains(@class,"milestone")]/h2/a'
                             '/em[text()="%s"]/../../..' % title)

            entry = row(upcoming)
            date = entry.find_element('css selector', '.date')
            progress = entry.find_element('css selector', '.roadmap-progress')
            details = entry.find_element('tag name', 'details')
            description = details.find_element('css selector', '.description')
            summary = details.find_element('tag name', 'summary')
            height = entry.rect['height']
            heading = entry.find_element('css selector', 'h2')
            self.assertLess(heading.rect['x'], date.rect['x'])
            self.assertLess(date.rect['x'], progress.rect['x'])
            self.assertEqual('50%', progress.find_element(
                'css selector', '.percent').text)
            links = progress.find_elements('css selector', '.legend a')
            self.assertEqual(3, len(links))
            self.assertIn('milestone=' + upcoming,
                          links[0].get_attribute('href'))
            self.assertIn('late', row(overdue).find_element(
                'css selector', '.date').text)
            self.assertIn('0', row(undated).find_element(
                'css selector', '.roadmap-no-tickets').text)
            self.assertFalse(description.is_displayed())
            summary.send_keys(' ')
            self.assertTrue(description.is_displayed())
            self.assertTrue(description.find_element(
                'link text', 'WikiStart').is_displayed())
            self.assertGreater(entry.rect['height'], height * 2)
            summary.send_keys(' ')
            self.assertFalse(description.is_displayed())
            self.assertAlmostEqual(height, entry.rect['height'], delta=1)

            driver.set_window_size(420, 900)
            self.assertLess(date.rect['y'], progress.rect['y'])
            viewport, list_right, last_row_right = driver.execute_script("""
              const list = document.querySelector('.roadmap .milestones');
              const rows = [...list.children];
              return [document.documentElement.clientWidth,
                      list.getBoundingClientRect().right,
                      Math.max(...rows.map(row => row.scrollWidth +
                                                   row.getBoundingClientRect().left))];
            """)
            self.assertLessEqual(list_right, viewport + 1)
            self.assertLessEqual(last_row_right, viewport + 1)

            tc.notfind('Milestone: +<em>%s</em>' % completed)
            tc.click('#showcompleted')
            tc.click('#hidenoduedate')
            tc.submit(formname='prefs')
            tc.find('Milestone: +<em>%s</em>' % completed)
            tc.notfind('Milestone: +<em>%s</em>' % undated)
            row(upcoming).find_element('css selector', 'h2 a').click()
            tc.url(self._tester.url + '/milestone/' + upcoming, regexp=False)
            tc.find('Roadmap description with')
        finally:
            driver.set_window_size(window['width'], window['height'])


class TestMilestoneAddAttachment(FunctionalTestCaseSetup):
    def runTest(self):
        """Add attachment to a milestone. Test that the attachment
        button reads 'Attach file' when no files have been attached, and
        'Attach another file' when there are existing attachments.
        Feature added in https://trac.edgewall.org/ticket/10281."""
        name = self._tester.create_milestone()
        self._tester.go_to_milestone(name)
        tc.find("Attach file")
        filename = self._tester.attach_file_to_milestone(name)

        self._tester.go_to_milestone(name)
        tc.find("Attach another file")
        tc.find(r'Attachments[ \n]+<span class="trac-count">\(1\)</span>')
        tc.find(re.escape(filename))
        tc.find(r'Download all attachments as:\s+<a rel="nofollow" '
                'href="/zip-attachment/milestone/%s/">.zip</a>' % name)


class TestMilestoneClose(FunctionalTestCaseSetup):
    """Close a milestone and verify that tickets are retargeted
    to the selected milestone"""
    def runTest(self):
        name = self._tester.create_milestone()
        tid1 = self._tester.create_ticket(info={'milestone': name})
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'action', 'resolve')
        tc.formvalue('propertyform',
                     'action_resolve_resolve_resolution', 'fixed')
        tc.submit('submit')

        # Check that hint is shown when there are no open tickets to retarget
        self._tester.go_to_milestone(name)
        tc.submit(formname='editmilestone')
        tc.find("There are no open tickets associated with this milestone.")

        retarget_to = self._tester.create_milestone()

        # Check that open tickets retargeted, closed not retargeted
        tid2 = self._tester.create_ticket(info={'milestone': name})
        self._tester.go_to_milestone(name)
        completed = format_datetime(datetime_now(tz=utc) - timedelta(hours=1),
                                    tzinfo=localtz, locale=locale_en)
        tc.submit(formname='editmilestone')
        tc.formvalue('edit', 'completed', True)
        tc.formvalue('edit', 'completeddate', completed)
        tc.formvalue('edit', 'target', retarget_to)
        tc.submit('save')

        tc.url(self._tester.url + '/milestone/%s' % name, regexp=False)
        tc.find('The open tickets associated with milestone "%s" '
                'have been retargeted to milestone "%s".'
                % (name, retarget_to))
        tc.find("Completed")

        # Closed ticket will not be retargeted.
        self._tester.go_to_ticket(tid1)
        tc.find('<a class="closed milestone" href="/milestone/%(name)s" '
                'title="Completed .+ ago (.+)">%(name)s</a>'
                % {'name': name})
        tc.notfind('changed from <em>%s</em> to <em>%s</em>'
                   % (name, retarget_to))
        tc.notfind("Ticket retargeted after milestone closed")
        # Open ticket will be retargeted.
        self._tester.go_to_ticket(tid2)
        tc.find('<a class="milestone" href="/milestone/%(name)s" '
                'title="No date set">%(name)s</a>' % {'name': retarget_to})
        find_field_change(name, retarget_to)
        tc.find("Ticket retargeted after milestone closed")


class TestMilestoneDelete(FunctionalTestCaseSetup):
    def runTest(self):
        """Delete a milestone and verify that tickets are retargeted
        to the selected milestone."""
        def submit_delete(name, retarget_to=None, tid=None):
            tc.submit('delete', 'delete-confirm')
            tc.url(self._tester.url + '/roadmap', regexp=False)
            tc.find('The milestone "%s" has been deleted.' % name)
            tc.notfind('Milestone:.*%s' % name)
            retarget_notice = 'The tickets associated with milestone "%s" ' \
                              'have been retargeted to milestone "%s".' \
                              % (name, str(retarget_to))
            if retarget_to is not None:
                tc.find('Milestone:.*%s' % retarget_to)
            if tid is not None:
                tc.find(retarget_notice)
                self._tester.go_to_ticket(tid)
                tc.find('by <span class="trac-author-user">admin</span>,'
                        r'[ \n]+<a .*>\d+ seconds? ago</a>')
                if retarget_to is not None:
                    tc.find('<a class="milestone" href="/milestone/%(name)s" '
                            'title="No date set">%(name)s</a>'
                            % {'name': retarget_to})
                    find_field_change(name, retarget_to)
                else:
                    tc.find('<th class="missing" id="h_milestone">'
                            '[ \n]*Milestone:[ \n]*</th>')
                    find_field_deleted(name)
                tc.find("Ticket retargeted after milestone deleted")
            else:
                tc.notfind(retarget_notice)

        # No tickets associated with milestone to be retargeted
        name = self._tester.create_milestone()
        self._tester.go_to_milestone(name)
        tc.submit(formname='deletemilestone')
        tc.find("There are no tickets associated with this milestone.")
        submit_delete(name)

        # Don't select a milestone to retarget to
        name = self._tester.create_milestone()
        tid = self._tester.create_ticket(info={'milestone': name})
        self._tester.go_to_milestone(name)
        tc.submit(formname='deletemilestone')
        submit_delete(name, tid=tid)

        # Select a milestone to retarget to
        name = self._tester.create_milestone()
        retarget_to = self._tester.create_milestone()
        tid = self._tester.create_ticket(info={'milestone': name})
        self._tester.go_to_milestone(name)
        tc.submit(formname='deletemilestone')
        tc.formvalue('delete-confirm', 'target', retarget_to)
        submit_delete(name, retarget_to, tid)

        # Just navigate to the page and select cancel
        name = self._tester.create_milestone()
        tid = self._tester.create_ticket(info={'milestone': name})
        self._tester.go_to_milestone(name)
        tc.submit(formname='deletemilestone')
        tc.submit('cancel', 'delete-confirm')

        tc.url(self._tester.url + '/milestone/%s' % name, regexp=False)
        tc.notfind('The milestone "%s" has been deleted.' % name)
        tc.notfind('The tickets associated with milestone "%s" '
                   'have been retargeted to milestone' % name)
        self._tester.go_to_ticket(tid)
        tc.find('<a class="milestone" href="/milestone/%(name)s" '
                'title="No date set">%(name)s</a>' % {'name': name})
        find_field_deleted(name, False)
        tc.notfind("Ticket retargeted after milestone deleted<br>")

        # No attachments associated with milestone
        name = self._tester.create_milestone()
        self._tester.go_to_milestone(name)
        tc.submit(formname='deletemilestone')
        tc.notfind("The following attachments will also be deleted:")
        tc.submit('delete', 'delete-confirm')
        tc.find('The milestone "%s" has been deleted.' % name)
        tc.url(self._tester.url + '/roadmap', regexp=False)

        # Attachments associated with milestone
        name = self._tester.create_milestone()
        filename = self._tester.attach_file_to_milestone(name)
        self._tester.go_to_milestone(name)
        tc.submit(formname='deletemilestone')
        tc.find("The following attachments will also be deleted:")
        tc.find(filename)
        tc.submit('delete', 'delete-confirm')
        tc.find('The milestone "%s" has been deleted.' % name)
        tc.url(self._tester.url + '/roadmap', regexp=False)


class TestMilestoneRename(FunctionalTestCaseSetup):
    def runTest(self):
        """Rename a milestone and verify that the rename is shown in the
        change history for the associated tickets."""
        name = self._tester.create_milestone()
        new_name = random_unique_camel()
        tid = self._tester.create_ticket(info={'milestone': name})

        self._tester.go_to_milestone(name)
        tc.submit(formname='editmilestone')
        tc.formvalue('edit', 'name', new_name)
        tc.submit('save')

        tc.url(self._tester.url + '/milestone/' + new_name, regexp=False)
        tc.find("Your changes have been saved.")
        tc.find(r"<h1>Milestone %s</h1>" % new_name)
        self._tester.go_to_ticket(tid)
        tc.find('by <span class="trac-author-user">admin</span>,'
                r'[ \n]+<a .*>\d+ seconds? ago</a>')
        tc.find('<a class="milestone" href="/milestone/%(name)s" '
                'title="No date set">%(name)s</a>' % {'name': new_name})
        find_field_change(name, new_name)
        tc.find("Milestone renamed")


class TestMilestoneGroupedProgress(FunctionalTestCaseSetup):
    def runTest(self):
        """Verify that grouped progress bar is displayed with proper
        owner/reporter and link obfuscation.
        """
        name = self._tester.create_milestone()
        self._tester.create_ticket(info={'milestone': name,
                                         'owner': 'user1@example.com'})
        self._tester.go_to_milestone(name)

        # Owner should not be obfuscated.
        tc.click('#stats select[name="by"] option[value="owner"]')
        tc.find('<th scope="row">[ \t\n]+'
                '<a href="[^"]+">'
                '<span class="trac-author">user1@example.com</span>')
        tc.find('<form id="stats" class="trac-groupprogress" [^>]+>.*'
                '<td class="open" style="width: 100%">[ \t\n]+'
                '<a href="[^"]+" title="1/1 active">', 's')

        driver = b.driver
        window = driver.get_window_size()
        try:
            for width in (500, 820, 1280):
                driver.set_window_size(width, 850)
                with self.subTest(width=width):
                    outside = driver.execute_script("""
                      const stats = document.getElementById("stats");
                      const bounds = stats.getBoundingClientRect();
                      const right = Math.min(bounds.right,
                                             document.documentElement.clientWidth);
                      return [...stats.querySelectorAll(
                        "fieldset, select, th a, td.open a, .percent"
                      )].filter(el => {
                        const rect = el.getBoundingClientRect();
                        return !rect.width || rect.left < bounds.left - 1 ||
                               rect.right > right + 1;
                      }).map(el => el.tagName + "." + el.className);
                    """)
                    self.assertEqual([], outside)
        finally:
            driver.set_window_size(window['width'], window['height'])

        # Owner should be obfuscated.
        self._tester.logout()
        self._tester.go_to_milestone(name)
        tc.click('#stats select[name="by"] option[value="owner"]')
        tc.find('<th scope="row">[ \t\n]+'
                '<span class="trac-author">user1@…</span>')
        tc.find('<form id="stats" class="trac-groupprogress" [^>]+>.*'
                '<td class="open" style="width: 100%">[ \t\n]+'
                '<a title="1/1 active">', 's')
        self._tester.login('admin')


class RegressionTestRev5994(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of the column label fix in r5994"""
        env = self._testenv.get_trac_environment()
        env.config.set('ticket-custom', 'custfield', 'text')
        env.config.set('ticket-custom', 'custfield.label', 'Custom Field')
        env.config.save()
        try:
            self._tester.go_to_query()
            tc.find('<label>( |\\n)*<input[^<]*value="custfield"'
                    '[^<]*>( |\\n)*Custom Field( |\\n)*</label>', 's')
        finally:
            pass
            #env.config.set('ticket', 'restrict_owner', 'no')
            #env.config.save()


class RegressionTestTicket4447(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/4447"""
        ticketid = self._tester.create_ticket("Hello World")
        env = self._testenv.get_trac_environment()
        env.config.set('ticket-custom', 'newfield', 'text')
        env.config.set('ticket-custom', 'newfield.label',
                       'Another Custom Field')
        env.config.save()

        self._tester.add_comment(ticketid)
        tc.notfind('<strong class="trac-field-newfield">Another Custom Field'
                   '</strong>[ \n]+<em></em>[ \n]+deleted')
        tc.notfind('<strong class="trac-field-newfield">Another Custom Field'
                   '</strong>[ \n]*set to <em>')


class RegressionTestTicket4630a(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/4630 a"""
        env = self._testenv.get_trac_environment()
        env.config.set('ticket', 'restrict_owner', 'yes')
        env.config.save()
        try:
            # Make sure 'user' has logged in.
            self._tester.go_to_front()
            self._tester.logout()
            self._tester.login('user')
            self._tester.go_to_front()
            self._tester.logout()
            self._tester.login('joe')
            self._tester.go_to_front()
            self._tester.logout()
            self._tester.login('admin')
            self._tester.create_ticket()
            tc.toggle_foldable('#propertyform .foldable')
            tc.formvalue('propertyform', 'action', 'reassign')
            tc.find('reassign_reassign_owner')
            tc.formvalue('propertyform', 'action_reassign_reassign_owner',
                         'user')
            tc.submit('submit')
        finally:
            # Undo the config change for now since this (failing)
            # regression test causes problems for later tests.
            env.config.set('ticket', 'restrict_owner', 'no')
            env.config.save()


class RegressionTestTicket4630b(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/4630 b"""
        # NOTE: this must be run after RegressionTestTicket4630 (user must
        # have logged in)
        from trac.perm import PermissionSystem
        env = self._testenv.get_trac_environment()
        perm = PermissionSystem(env)
        users = perm.get_users_with_permission('TRAC_ADMIN')
        self.assertEqual(users, ['admin'])
        users = perm.get_users_with_permission('TICKET_MODIFY')
        self.assertEqual(sorted(users), ['admin', 'joe', 'user'])


class RegressionTestTicket5022(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5022
        """
        summary = 'RegressionTestTicket5022'
        ticket_id = self._tester.create_ticket(summary)
        tc.go(self._tester.url + '/newticket?id=%s' % ticket_id)
        tc.notfind(summary)


class RegressionTestTicket5394a(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5394 a
        Order user list alphabetically in (re)assign action
        """
        # set restrict_owner config
        env = self._testenv.get_trac_environment()
        env.config.set('ticket', 'restrict_owner', 'yes')
        env.config.save()

        self._tester.go_to_front()
        self._tester.logout()

        test_users = ['alice', 'bob', 'jane', 'john', 'charlie', 'alan',
                      'zorro']
        # Apparently it takes a sec for the new user to be recognized by the
        # environment.  So we add all the users, then log in as the users
        # in a second loop.  This should be faster than adding a sleep(1)
        # between the .adduser and .login steps.
        for user in test_users:
            self._testenv.adduser(user)
        for user in test_users:
            self._tester.login(user)
            self._tester.go_to_front()
            self._tester.logout()

        self._tester.login('admin')

        self._tester.create_ticket("regression test 5394a")

        options = 'name="action_reassign_reassign_owner">' + \
            ''.join('<option[^>]*>%s</option>' % user for user in
                    sorted(test_users + ['admin', 'joe', 'user']))
        tc.find(options, 's')
        # We don't have a good way to fully delete a user from the Trac db.
        # Once we do, we may want to cleanup our list of users here.


class RegressionTestTicket5394b(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5394 b
        Order user list alphabetically on new ticket page
        """
        # Must run after RegressionTestTicket5394a
        self._tester.go_to_front()
        tc.follow('New Ticket')
        tc.find('Create New Ticket')

        test_users = ['alice', 'bob', 'jane', 'john', 'charlie', 'alan',
                      'zorro']
        options = '.*'.join(sorted(test_users + ['admin', 'user']))
        tc.find(options, 's')


# TODO: this should probably be changed to be a testsuite derived from
# TestSetup
class RegressionTestTicket5497prep(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5497 prep
        When the component is changed, the owner should update to the
        default owner of the component.
        If component is changed and the owner is changed (reassigned action
        for open tickets in the basic workflow), the owner should be the
        specified owner, not the owner of the component.
        """
        # The default owner for the component we're using for this testcase
        # is 'user', and we'll manually assign to 'admin'.
        self._tester.create_component('regression5497', 'user')


class RegressionTestTicket5497a(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5497 a
        Open ticket, component changed, owner not changed"""
        self._tester.create_ticket("regression test 5497a")
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'field-component', 'regression5497')
        tc.submit('submit')
        tc.find(regex_owned_by('user'))


class RegressionTestTicket5497b(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5497 b
        Open ticket, component changed, owner changed"""
        self._tester.create_ticket("regression test 5497b")
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'field-component', 'regression5497')
        tc.formvalue('propertyform', 'action', 'reassign')
        tc.formvalue('propertyform', 'action_reassign_reassign_owner',
                     'admin')
        tc.submit('submit')
        tc.notfind(regex_owned_by('user'))
        tc.find(regex_owned_by('admin'))


class RegressionTestTicket5497c(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5497 c
        New ticket, component changed, owner not changed"""
        self._tester.create_ticket("regression test 5497c",
                                   {'component':'regression5497'})
        tc.find(regex_owned_by('user'))


class RegressionTestTicket5497d(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5497 d
        New ticket, component changed, owner changed"""
        self._tester.create_ticket("regression test 5497d",
                                   {'component': 'regression5497',
                                    'owner': 'admin'})
        tc.find(regex_owned_by('admin'))


class RegressionTestTicket5602(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5602"""
        # Create a set of tickets, and assign them all to a milestone
        milestone = self._tester.create_milestone()
        ids = [self._tester.create_ticket(info={'milestone': milestone})
               for x in range(5)]
        # Need a ticket in each state: new, assigned, accepted, closed,
        # reopened
        # leave ids[0] as new
        # make ids[1] be assigned
        self._tester.go_to_ticket(ids[1])
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'action', 'reassign')
        tc.formvalue('propertyform', 'action_reassign_reassign_owner',
                     'admin')
        tc.submit('submit')
        # make ids[2] be accepted
        self._tester.go_to_ticket(ids[2])
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'action', 'accept')
        tc.submit('submit')
        # make ids[3] be closed
        self._tester.go_to_ticket(ids[3])
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'action', 'resolve')
        tc.formvalue('propertyform', 'action_resolve_resolve_resolution',
                     'fixed')
        tc.submit('submit')
        # make ids[4] be reopened
        self._tester.go_to_ticket(ids[4])
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'action', 'resolve')
        tc.formvalue('propertyform', 'action_resolve_resolve_resolution',
                     'fixed')
        tc.submit('submit')
        # FIXME: we have to wait a second to avoid "IntegrityError: columns
        # ticket, time, field are not unique"
        time.sleep(1)
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'action', 'reopen')
        tc.submit('submit')
        tc.notfind("Python Traceback")

        # Go to the milestone and follow the links to the closed and active
        # tickets.
        tc.go(self._tester.url + "/roadmap")
        tc.follow(milestone)

        tc.follow("closed:")
        tc.find("Resolution:[ \n]+fixed")

        tc.back()
        tc.follow("active:")
        tc.find("Status:[ \n]+new")
        tc.find("Status:[ \n]+assigned")
        tc.find("Status:[ \n]+accepted")
        tc.notfind("Status:[ \n]+closed")
        tc.find("Status:[ \n]+reopened")


class RegressionTestTicket5687(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5687"""
        self._tester.go_to_front()
        self._tester.logout()
        self._tester.login('user')
        self._tester.create_ticket()
        self._tester.logout()
        self._tester.login('admin')


class RegressionTestTicket5930(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/5930
        TypeError: from_string() takes exactly 3 non-keyword arguments (4
        given)
        Caused by a saved query
        """
        self._tester.create_report('Saved Query', 'query:version=1.0', '')
        tc.notfind(internal_error)
        tc.submit(formname='trac-report-edit')
        tc.find("Modify Query:")
        tc.find("Save query")
        # TODO: Add a testcase for the following:
        # Can you also throw in addition of a 1.0 ticket and a 2.0 ticket
        # as part of the demo env, then see that only the correct one shows
        # up in the report?


class RegressionTestTicket6747(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/6747"""
        env = self._testenv.get_trac_environment()
        env.config.set('ticket-workflow', 'resolve.operations',
                       'set_resolution,set_owner')
        env.config.set('ticket-workflow', 'resolve.set_owner',
                       'a_specified_owner')
        env.config.save()

        try:
            self._tester.create_ticket("RegressionTestTicket6747")
            tc.find("a_specified_owner")
            tc.notfind("a_specified_owneras")

        finally:
            # Undo the config change to avoid causing problems for later
            # tests.
            env.config.set('ticket-workflow', 'resolve.operations',
                           'set_resolution')
            env.config.remove('ticket-workflow', 'resolve.set_owner')
            env.config.save()


class RegressionTestTicket6879a(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/6879 a

        Make sure that previewing a close does not make the available actions
        be those for the close status.
        """
        # create a ticket, then preview resolving the ticket twice
        self._tester.create_ticket("RegressionTestTicket6879 a")
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'action', 'resolve')
        tc.formvalue('propertyform', 'action_resolve_resolve_resolution',
                     'fixed')
        tc.submit('preview')
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'action', 'resolve')
        tc.submit('preview')


class RegressionTestTicket6879b(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/6879 a

        Make sure that previewing a close does not make the available actions
        be those for the close status.
        """
        # create a ticket, then preview resolving the ticket twice
        self._tester.create_ticket("RegressionTestTicket6879 b")
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'action', 'resolve')
        tc.formvalue('propertyform', 'action_resolve_resolve_resolution',
                     'fixed')
        tc.submit('preview')
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'action', 'resolve')
        tc.submit('submit')


class RegressionTestTicket6912a(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/6912 a"""
        self._tester.create_component(name='RegressionTestTicket6912a',
                                      owner='')


class RegressionTestTicket6912b(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/6912 b"""
        self._tester.create_component(name='RegressionTestTicket6912b',
                                      owner='admin')
        tc.follow('RegressionTestTicket6912b')
        tc.formvalue('edit', 'owner', '')
        tc.submit('save', formname='edit')
        tc.find('RegressionTestTicket6912b</a>[ \n]*</td>[ \n]*'
                '<td class="owner"></td>', 's')


class RegressionTestTicket7821group(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/7821 group.
        """
        env = self._testenv.get_trac_environment()
        saved_default_query = env.config.get('query', 'default_query')
        default_query = 'status!=closed&order=status&group=status&max=42' \
                        '&desc=1&groupdesc=1&col=summary|status|cc' \
                        '&cc~=$USER'
        env.config.set('query', 'default_query', default_query)
        env.config.save()
        try:
            self._tester.create_ticket('RegressionTestTicket7821 group')
            self._tester.go_to_query()
            # $USER
            tc.find('<input type="text" name="0_cc"[ \n]+value="admin"'
                    ' size="[0-9]+"/>')
            # col
            tc.find('<input type="checkbox" name="col" checked="checked"'
                    ' value="summary"/>')
            tc.find('<input type="checkbox" name="col" value="owner"/>')
            tc.find('<input type="checkbox" name="col" checked="checked"'
                    ' value="status"/>')
            tc.find('<input type="checkbox" name="col" checked="checked"'
                    ' value="cc"/>')
            # group
            tc.find('<option selected="selected" value="status">Status'
                    '</option>')
            # groupdesc
            tc.find('<input type="checkbox" name="groupdesc" id="groupdesc"'
                    ' checked="checked"/>')
            # max
            tc.find('<input type="text" name="max" id="max" size="[0-9]*?"'
                    '[ \n]+value="42"/>')
            # col in results
            tc.find('<a title="Sort by Ticket [(]ascending[)]"[ \n]+href')
            tc.find('<a title="Sort by Summary [(]ascending[)]"[ \n]+href')
            tc.find('<a title="Sort by Status [(]ascending[)]"[ \n]+href')
            tc.find('<a title="Sort by Cc [(]ascending[)]"[ \n]+href')
            tc.notfind('<a title="Sort by Owner "')
        finally:
            env.config.set('query', 'default_query', saved_default_query)
            env.config.save()


class RegressionTestTicket7821var(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/7821 var"""
        env = self._testenv.get_trac_environment()
        saved_default_query = env.config.get('query', 'default_query')
        saved_restrict_owner = env.config.get('ticket', 'restrict_owner')
        default_query = '?status=!closed&cc=~$USER&owner=$USER'
        env.config.set('query', 'default_query', default_query)
        env.config.set('ticket', 'restrict_owner', 'no')
        env.config.save()
        try:
            self._tester.create_ticket('RegressionTestTicket7821 var')
            self._tester.go_to_query()
            # $USER in default_query
            tc.find('<input type="text" name="0_owner"[ \n]+value="admin"'
                    ' size="[0-9]+"/>')
            tc.find('<input type="text" name="0_cc"[ \n]+value="admin"'
                    ' size="[0-9]+"/>')
            # query:owner=$USER&or&cc~=$USER
            tc.go(self._tester.url +
                  '/intertrac/query:owner=$USER&or&cc~=$USER')
            tc.url(self._tester.url + '/query?owner=%24USER&or&'
                   'cc=~%24USER&order=priority', regexp=False)
            tc.find('<input type="text" name="0_owner"[ \n]+value="admin"'
                    ' size="[0-9]+"/>')
            tc.find('<input type="text" name="1_cc"[ \n]+value="admin"'
                    ' size="[0-9]+"/>')
        finally:
            env.config.set('query', 'default_query', saved_default_query)
            env.config.set('ticket', 'restrict_owner', saved_restrict_owner)
            env.config.save()


class RegressionTestTicket8247(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/8247
        Author field of ticket comment corresponding to the milestone removal
        was always 'anonymous'."""
        name = "MilestoneRemove"
        self._tester.create_milestone(name)
        id = self._tester.create_ticket(info={'milestone': name})
        ticket_url = self._tester.url + "/ticket/%d" % id
        tc.go(ticket_url)
        tc.find(name)
        tc.go(self._tester.url + "/admin/ticket/milestones")
        tc.formvalue('milestone_table', 'sel', name)
        tc.submit('remove')
        tc.go(ticket_url)
        find_field_deleted(name)
        tc.find('by <span class="trac-author-user">admin</span>,'
                r'[ \n]+<a .*>\d+ seconds? ago</a>')
        tc.notfind('</a> ago by anonymous')


class RegressionTestTicket8861(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/8816
        When creating a milestone with an already existing name, you get
        a warning. After changing the name you will find that the original
        milestone with that name is renamed instead of a new one being
        created."""
        name = "8861Milestone"
        self._tester.create_milestone(name)
        tc.go(self._tester.url + "/milestone?action=new")
        tc.formvalue('edit', 'name', name)
        tc.submit('Add milestone')
        tc.find('Milestone "%s" already exists' % name)
        tc.formvalue('edit', 'name', name + '__')
        tc.submit('Add milestone')
        tc.go(self._tester.url + "/roadmap")
        tc.find('Milestone: +<em>%s</em>' % name)
        tc.find('Milestone: +<em>%s</em>' % (name + '__'))


class RegressionTestTicket9084(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/9084"""
        ticketid = self._tester.create_ticket()
        self._tester.add_comment(ticketid)
        self._tester.go_to_ticket(ticketid)
        tc.click('[href="#comment:1"]')
        tc.move_to('[id="comment:1"]')
        tc.submit(formname='reply-to-comment-1')
        tc.formvalue('propertyform', 'comment', random_sentence(3))
        tc.submit('Submit changes')
        tc.notfind('AssertionError')


class RegressionTestTicket9981(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/9981"""
        tid1 = self._tester.create_ticket()
        self._tester.add_comment(tid1)
        tc.toggle_foldable('#propertyform .foldable')
        tc.formvalue('propertyform', 'action', 'resolve')
        tc.submit('submit')
        tid2 = self._tester.create_ticket()
        comment = '[comment:1:ticket:%s]' % tid1
        self._tester.add_comment(tid2, comment)
        self._tester.go_to_ticket(tid2)
        tc.find('<a class="closed ticket"[ \t\n]+'
                'href="/ticket/%(num)s#comment:1"' % {'num': tid1})


class RegressionTestTicket10010(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/10010
        Allow configuring the default retargeting option when closing or
        deleting a milestone."""
        m1 = self._tester.create_milestone()
        m2 = self._tester.create_milestone()
        self._tester.create_ticket(info={'milestone': m1})
        def go_to_and_find_markup(markup, find=True):
            self._tester.go_to_milestone(m1)
            tc.submit(formname='editmilestone')
            if find:
                tc.find(markup)
            else:
                tc.notfind(markup)
            self._tester.go_to_milestone(m1)
            tc.submit(formname='deletemilestone')
            if find:
                tc.find(markup)
            else:
                tc.notfind(markup)
        try:
            go_to_and_find_markup('<option selected="selected" ', False)
            self._testenv.set_config('milestone', 'default_retarget_to', m2)
            go_to_and_find_markup('<option selected="selected" '
                                  'value="%(name)s">%(name)s</option>' % {'name': m2})
            self._testenv.set_config('milestone', 'default_retarget_to', m1)
            go_to_and_find_markup('<option selected="selected" ', False)
            self._testenv.set_config('milestone', 'default_retarget_to', '')
            go_to_and_find_markup('<option selected="selected" ', False)
        finally:
            self._testenv.remove_config('milestone', 'default_retarget_to')


class RegressionTestTicket10984(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/10984
        The milestone field should be hidden from the newticket, ticket
        and query forms when the user doesn't have MILESTONE_VIEW.
        """
        # Check that user with MILESTONE_VIEW can set and view the field
        self._tester.go_to_ticket()
        tc.find('<label for="field-milestone">Milestone:</label>')
        ticketid = self._tester.create_ticket(info={'milestone': 'milestone1'})
        self._tester.go_to_ticket(ticketid)
        tc.find(r'<label for="field-milestone">Milestone:</label>')
        tc.find(r'<option selected="selected" value="milestone1">')

        # Check that anonymous user w/o MILESTONE_VIEW doesn't see the field
        self._testenv.revoke_perm('anonymous', 'MILESTONE_VIEW')
        self._testenv.grant_perm('anonymous', 'TICKET_CREATE')
        self._testenv.grant_perm('anonymous', 'TICKET_MODIFY')
        self._tester.logout()
        try:
            self._tester.go_to_ticket()
            tc.notfind(r'<label for="field-milestone">Milestone:</label>')
            tc.notfind(r'<select id="field-milestone"')
            self._tester.go_to_ticket(ticketid)
            tc.notfind(r'<label for="field-milestone">Milestone:</label>')
            tc.notfind(r'<select id="field-milestone"')
        finally:
            self._tester.login('admin')
            self._testenv.revoke_perm('anonymous', 'TICKET_CREATE')
            self._testenv.revoke_perm('anonymous', 'TICKET_MODIFY')
            self._testenv.grant_perm('anonymous', 'MILESTONE_VIEW')


class RegressionTestTicket11028(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11028"""
        self._tester.go_to_roadmap()

        logged_out = False
        try:
            # Check that a milestone is found on the roadmap,
            # even for anonymous
            tc.find('<a href="/milestone/milestone1">[ \n]*'
                    'Milestone: +<em>milestone1</em>[ \n]*</a>')
            self._tester.logout()
            logged_out = True
            tc.find('<a href="/milestone/milestone1">[ \n]*'
                    'Milestone: +<em>milestone1</em>[ \n]*</a>')

            # Check that no milestones are found on the roadmap when
            # MILESTONE_VIEW is revoked
            self._testenv.revoke_perm('anonymous', 'MILESTONE_VIEW')
            tc.reload()
            tc.notfind(r'Milestone: +<em>milestone\d+</em>')

            # Check that roadmap can't be viewed without ROADMAP_VIEW

            self._testenv.revoke_perm('anonymous', 'ROADMAP_VIEW')
            self._tester.go_to_url(self._tester.url + '/roadmap')
            tc.find('<h1>Error: Forbidden</h1>')
        finally:
            # Restore state prior to test execution
            if logged_out:
                self._tester.login('admin')
            self._testenv.grant_perm('anonymous',
                                     ('ROADMAP_VIEW', 'MILESTONE_VIEW'))


class RegressionTestTicket11176(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11176
        Fine-grained permission checks should be enforced on the Report list
        page, the report pages and query pages."""
        self._testenv.enable_authz_permpolicy("""
            [ticket:*]
            anonymous = TICKET_VIEW
            [report:-1]
            anonymous = REPORT_VIEW
            [report:1]
            anonymous = REPORT_VIEW
            [report:2]
            anonymous = REPORT_VIEW
            [report:*]
            anonymous =
        """)
        self._tester.go_to_front()
        self._tester.logout()
        self._tester.go_to_view_tickets()
        try:
            # Check that permissions are enforced on the report list page
            tc.find(r'<a title="View report" '
                    r'href="/report/1">[ \n]*<em>\{1\}</em>')
            tc.find(r'<a title="View report" '
                    r'href="/report/2">[ \n]*<em>\{2\}</em>')
            for report_num in range(3, 9):
                tc.notfind(r'<a title="View report" '
                           r'href="/report/%(num)s">[ \n]*'
                           r'<em>\{%(num)s\}</em>' % {'num': report_num})
            # Check that permissions are enforced on the report pages
            tc.go(self._tester.url + '/report/1')
            tc.find(r'<h1>\{1\} Active Tickets[ \n]*'
                    r'(<span class="numrows">\(\d+ matches\)</span>)?'
                    r'[ \n]*</h1>')
            tc.go(self._tester.url + '/report/2')
            tc.find(r'<h1>\{2\} Active Tickets by Version[ \n]*'
                    r'(<span class="numrows">\(\d+ matches\)</span>)?'
                    r'[ \n]*</h1>')
            for report_num in range(3, 9):
                tc.go(self._tester.url + '/report/%d' % report_num)
                tc.find(r'<h1>Error: Forbidden</h1>')
            # Check that permissions are enforced on the query pages
            tc.go(self._tester.url + '/query?report=1')
            tc.find(r'<h1>Active Tickets '
                    r'<span class="numrows">\(\d+ matches\)</span></h1>')
            tc.go(self._tester.url + '/query?report=2')
            tc.find(r'<h1>Active Tickets by Version '
                    r'<span class="numrows">\(\d+ matches\)</span></h1>')
            for report_num in range(3, 9):
                tc.go(self._tester.url + '/query?report=%d' % report_num)
                tc.find(r'<h1>Error: Forbidden</h1>')
        finally:
            self._tester.login('admin')
            self._testenv.disable_authz_permpolicy()


class RegressionTestTicket11590(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression of https://trac.edgewall.org/ticket/11590"""
        report_id = self._tester.create_report('#11590', 'SELECT 1',
                                               '[. this report]')
        self._tester.go_to_view_tickets()
        tc.notfind(internal_error)
        tc.find('<a class="report" href="[^>"]*?/report/%s">this report</a>' %
                report_id)


class RegressionTestTicket11996(FunctionalTestCaseSetup):
    def runTest(self):
        """Field default value is only selected for new tickets.
        Test for regression https://trac.edgewall.org/ticket/11996
        """
        milestone = self._testenv.get_config('ticket', 'default_milestone')
        self._testenv.set_config('ticket', 'default_milestone', 'milestone3')
        try:
            self._tester.go_to_ticket()
            tc.find('<option selected="selected" value="milestone3">')
            self._tester.create_ticket(info={'milestone': ''})
            tc.find('<td headers="h_milestone">[ \n]*</td>')
            tc.notfind('<option value="milestone3" selected="selected">')
        finally:
            self._testenv.set_config('ticket', 'default_milestone', milestone)


class RegressionTestTicket12801(FunctionalTestCaseSetup):
    def runTest(self):
        """Textarea fields with plain format preserve newlines.
        Test for regression https://trac.edgewall.org/ticket/12801
        """
        env = self._testenv.get_trac_environment()
        try:
            env.config.set('ticket-custom', 't12801_plain', 'textarea')
            env.config.set('ticket-custom', 't12801_plain.format', '')
            env.config.set('ticket-custom', 't12801_wiki', 'textarea')
            env.config.set('ticket-custom', 't12801_wiki.format', 'wiki')
            env.config.save()

            tkt = self._tester.create_ticket(
                info={'description': "//**description field**//\n",
                      't12801_plain': "- //plain 1//\n- ~~plain 2~~\n",
                      't12801_wiki': "- ~~wiki 1~~\n- //wiki 2//\n"})
            tc.find(r'<em><strong>description field</strong></em>')
            tc.find(r'<td colspan="3" headers="h_t12801_plain">\n'
                    r'\s*- //plain 1//\n'
                    r'\s*<br />\n'
                    r'\s*- ~~plain 2~~\n'
                    r'\s*</td>')
            tc.find(r'<li><del>wiki 1</del>\s*</li>'
                    r'<li><em>wiki 2</em>\s*</li>')

            tc.go('%s/query?id=%s&&row=description&row=t12801_plain&'
                  'row=t12801_wiki' % (self._tester.url, tkt))
            tc.find(r'<em><strong>description field</strong></em>')
            tc.find(r'<td class="trac-colspan" colspan="[0-9]+">\n'
                    r'\s*- //plain 1//\n'
                    r'\s*<br />\n'
                    r'\s*- ~~plain 2~~\n'
                    r'\s*</td>')
            tc.find(r'<li><del>wiki 1</del>\s*</li>'
                    r'<li><em>wiki 2</em>\s*</li>')

        finally:
            for name in ('t12801_plain', 't12801_plain.format',
                         't12801_wiki', 't12801_wiki.format'):
                env.config.remove('ticket-custom', name)
            env.config.save()


class RegressionTestTicket12919(FunctionalTestCaseSetup):
    def runTest(self):
        """Test for regression https://trac.edgewall.org/ticket/12919"""
        self._tester.create_report('#12919.', "SELECT 'blah' as keywords", '')
        tc.find(r'<td class="fullrow keywords" colspan="100">blah\s*<hr />')


def functionalSuite(suite=None):
    if not suite:
        import trac.tests.functional
        suite = trac.tests.functional.functionalSuite()
    suite.addTest(TestTickets())
    suite.addTest(TestTicketDetailWidth())
    suite.addTest(TestTicketMaxSummarySize())
    suite.addTest(TestTicketAddAttachment())
    suite.addTest(TestTicketOptimizeAttachment())
    suite.addTest(TestTicketPreview())
    suite.addTest(TestTicketWikiCodeCopy())
    suite.addTest(TestNativeAutoPreview())
    suite.addTest(TestTicketAutoPreviewRetry())
    suite.addTest(TestTicketAutoPreviewStale())
    suite.addTest(TestTicketMarkdownNewTicket())
    suite.addTest(TestEditorTabOrder())
    suite.addTest(TestTicketFormattingToolbarIcons())
    suite.addTest(TestTicketMarkdownComment())
    suite.addTest(TestTicketMarkdownAttachment())
    suite.addTest(TestTicketDraftImagePickerBeforeSave())
    suite.addTest(TestTicketStoredImagePicker())
    suite.addTest(TestTicketOptimizePanelImage())
    suite.addTest(TestTicketResizeInlineImage())
    suite.addTest(TestTicketInlineImageFits())
    suite.addTest(TestTicketDropOnComment())
    suite.addTest(TestTicketPasteImageOnComment())
    suite.addTest(TestTicketPasteImagesKeepPosition())
    suite.addTest(TestTicketPasteCaretAndComposition())
    suite.addTest(TestTicketDropInsertHandlerFailure())
    suite.addTest(TestTicketDropReadOnlyTimeout())
    suite.addTest(TestTicketDropOnNewDescription())
    suite.addTest(TestTicketDraftImagePicker())
    suite.addTest(TestTicketDraftImageRemoval())
    suite.addTest(TestTicketPasteImageOnNewDescription())
    suite.addTest(TestTicketOptimizeDraftAttachment())
    suite.addTest(TestTicketAttachmentRefreshUsesFragment())
    suite.addTest(TestCommentKeyboardControls())
    suite.addTest(TestTicketMarkdownEditComment())
    suite.addTest(TestTicketMarkdownDescription())
    suite.addTest(TestTicketMarkdownRevertDescription())
    suite.addTest(TestTicketNoSummary())
    suite.addTest(TestTicketManipulator())
    suite.addTest(TestTicketAltFormats())
    suite.addTest(TestTicketCSVFormat())
    suite.addTest(TestTicketTabFormat())
    suite.addTest(TestTicketRSSFormat())
    suite.addTest(TestTicketSearch())
    suite.addTest(TestNonTicketSearch())
    suite.addTest(TestTicketWorkflowFields())
    suite.addTest(TestTicketHistory())
    suite.addTest(TestTicketHistoryDiff())
    suite.addTest(TestTicketHistoryInvalidCommentVersion())
    suite.addTest(TestTicketQueryLinks())
    suite.addTest(TestTicketQueryLinksQueryModuleDisabled())
    suite.addTest(TestTableSelectAll())
    suite.addTest(TestTicketQueryNarrowFilters())
    suite.addTest(TestTicketQueryDatePicker())
    suite.addTest(TestTicketQueryOrClause())
    suite.addTest(TestTicketQueryOrClauseScript())
    suite.addTest(TestTicketLongPropertyLabels())
    suite.addTest(TestTicketCustomFieldTextNoFormat())
    suite.addTest(TestTicketCustomFieldTextWikiFormat())
    suite.addTest(TestTicketCustomFieldTextAreaNoFormat())
    suite.addTest(TestTicketCustomFieldTextAreaWikiFormat())
    suite.addTest(TestTicketCustomFieldTextReferenceFormat())
    suite.addTest(TestTicketCustomFieldTextListFormat())
    suite.addTest(RegressionTestTicket10828())
    suite.addTest(TestTicketTimeline())
    suite.addTest(TestNewReport())
    suite.addTest(TestReportRealmDecoration())
    suite.addTest(TestReportDynamicVariables())
    suite.addTest(TestTicketTablesNarrowLayout())
    suite.addTest(TestReportSorting())
    suite.addTest(TestMilestone())
    suite.addTest(TestCompactRoadmap())
    suite.addTest(TestMilestoneAddAttachment())
    suite.addTest(TestMilestoneClose())
    suite.addTest(TestMilestoneDelete())
    suite.addTest(TestMilestoneRename())
    suite.addTest(TestMilestoneGroupedProgress())
    suite.addTest(RegressionTestRev5994())

    suite.addTest(RegressionTestTicket4447())
    suite.addTest(RegressionTestTicket4630a())
    suite.addTest(RegressionTestTicket4630b())
    suite.addTest(RegressionTestTicket5022())
    suite.addTest(RegressionTestTicket5394a())
    suite.addTest(RegressionTestTicket5394b())
    suite.addTest(RegressionTestTicket5497prep())
    suite.addTest(RegressionTestTicket5497a())
    suite.addTest(RegressionTestTicket5497b())
    suite.addTest(RegressionTestTicket5497c())
    suite.addTest(RegressionTestTicket5497d())
    suite.addTest(RegressionTestTicket5602())
    suite.addTest(RegressionTestTicket5687())
    suite.addTest(RegressionTestTicket5930())
    suite.addTest(RegressionTestTicket6747())
    suite.addTest(RegressionTestTicket6879a())
    suite.addTest(RegressionTestTicket6879b())
    suite.addTest(RegressionTestTicket6912a())
    suite.addTest(RegressionTestTicket6912b())
    suite.addTest(RegressionTestTicket7821group())
    suite.addTest(RegressionTestTicket7821var())
    suite.addTest(RegressionTestTicket8247())
    suite.addTest(RegressionTestTicket8861())
    suite.addTest(RegressionTestTicket9084())
    suite.addTest(RegressionTestTicket9981())
    suite.addTest(RegressionTestTicket10010())
    suite.addTest(RegressionTestTicket10984())
    suite.addTest(RegressionTestTicket11028())
    suite.addTest(RegressionTestTicket11176())
    suite.addTest(RegressionTestTicket11590())
    suite.addTest(RegressionTestTicket11996())
    suite.addTest(RegressionTestTicket12801())
    suite.addTest(RegressionTestTicket12919())

    return suite


test_suite = functionalSuite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
