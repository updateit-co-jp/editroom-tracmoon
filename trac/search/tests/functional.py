#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Copyright (C) 2016-2026 Edgewall Software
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

from trac.tests.functional import FunctionalTestCaseSetup, b, tc


class TestSearchFilterSelection(FunctionalTestCaseSetup):
    def runTest(self):
        """Check persistence of search filters in session (#11292)."""
        filters = ['milestone', 'changeset', 'ticket', 'wiki']
        def setfilters(checked):
            for i, f in enumerate(filters):
                tc.formvalue('fullsearch', f, checked[i])
        def checkfilters(checked):
            for i, f in enumerate(filters):
                is_checked = r'id="%s"[^>]* checked="checked"' % f
                if checked[i]:
                    tc.find(is_checked)
                else:
                    tc.notfind(is_checked)
        self._tester.go_to_front()
        # First sequence:
        tc.follow('^Search')
        seq_a = [True, False, True, False]
        setfilters(seq_a)
        tc.formvalue('fullsearch', 'q', 'anything...')
        tc.submit()
        # In the result page, the filters checkboxes reflect what's
        # been selected
        checkfilters(seq_a)
        # Now, this selection also persists after resetting the search page
        tc.follow('^Search')
        checkfilters(seq_a)
        # Second sequence:
        seq_b = [False, True, False, True]
        setfilters(seq_b)
        tc.formvalue('fullsearch', 'q', 'anything...')
        tc.submit()
        checkfilters(seq_b)
        tc.follow('^Search')
        checkfilters(seq_b)


class TestSearchExcerptHistory(FunctionalTestCaseSetup):
    def runTest(self):
        """Restored search results use the current login's excerpt choice."""
        driver = b.driver

        def option():
            return driver.find_element('id', 'trac-search-excerpts')

        def check(expected):
            self.assertEqual(expected, option().is_selected())
            self.assertTrue(driver.execute_script("""
                const results = document.querySelectorAll(
                    "#results .result-excerpt");
                return results.length > 0 && Array.from(results).every(
                    el => el.hidden !== arguments[0]);
            """, expected))

        tc.go(self._tester.url + '/search?wiki=on&noquickjump=1&q=Trac&page=1')
        initial = option().is_selected()
        driver.find_element('css selector', '.paging a[href*="page=2"]').click()
        option().click()
        try:
            check(not initial)
            driver.back()
            check(not initial)
            driver.forward()
            check(not initial)
            # Also cover engines that keep the original document in memory.
            driver.execute_script("""
                const box = arguments[0];
                box.checked = !box.checked;
                document.querySelectorAll("#results .result-excerpt")
                    .forEach(el => { el.hidden = !box.checked; });
                window.dispatchEvent(new PageTransitionEvent(
                    "pageshow", {persisted: true}));
            """, option())
            check(not initial)
        finally:
            driver.execute_script("""
                arguments[0].checked = arguments[1];
                arguments[0].dispatchEvent(new Event("change"));
            """, option(), initial)


class TestSearchHighlightQuery(FunctionalTestCaseSetup):
    def runTest(self):
        """Highlight the full search value, excluding the URL fragment."""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait

        value = 'highlight=exact'
        tid = self._tester.create_ticket(value)
        href = '%s/search?noquickjump=1&ticket=on&q=%s#results' % (
            self._tester.url, value)
        tc.go(href)
        selector = '#results a[href$="/ticket/%s"] .searchword0' % tid
        match = WebDriverWait(b.driver, 5).until(
            lambda d: d.find_element(By.CSS_SELECTOR, selector))
        self.assertEqual(value, match.text)


class TestWikiSearchAnchor(FunctionalTestCaseSetup):
    def runTest(self):
        """Explicit Wiki search anchors take precedence over search terms."""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        from trac.wiki.model import WikiPage

        name = 'SearchAnchorPage'
        page = WikiPage(self._testenv.get_trac_environment(), name)
        padding = 'plain text\n\n' * 120
        page.text = ('anchorquery secondterm\n\n'
                     '[#/目標語 first] [#?目標語 last]\n\n'
                     + padding + '目標語\n\n' + padding + '目標語\n\n' + padding)
        page.save('admin', 'Create page with search anchors')
        self.addCleanup(page.delete)

        driver = b.driver
        wait = WebDriverWait(driver, 5)
        url = self._tester.url + '/search?wiki=on&noquickjump=1'
        tc.go(url + '&q=anchorquery+secondterm')
        driver.find_element(By.CSS_SELECTOR,
                            '#results a[href$="/wiki/%s"]' % name).click()

        def highlighted():
            return driver.execute_script("""
                return Array.from(document.querySelectorAll(
                    '#wikipage .searchword0, #wikipage .searchword1'
                ), el => el.textContent);
            """)

        terms = ['anchorquery', 'secondterm']
        wait.until(lambda d: highlighted() == terms)
        for label, index in [('last', 1), ('first', 0)]:
            driver.find_element(By.LINK_TEXT, label).click()
            wait.until(lambda d: highlighted() == ['目標語', '目標語'])
            wait.until(lambda d: d.execute_script("""
                const hit = document.querySelectorAll(
                    '#wikipage .searchword0')[arguments[0]];
                if (!hit) return false;
                const pos = hit.getBoundingClientRect();
                return pos.bottom > 0 && pos.top < window.innerHeight;
            """, index))
        driver.back()
        wait.until(lambda d: '#?' in d.current_url)
        driver.back()
        wait.until(lambda d: highlighted() == terms)


class TestSearchHighlightMixedChildren(FunctionalTestCaseSetup):
    def runTest(self):
        """Highlight repeated matches without skipping adjacent elements."""
        self._tester.go_to_front()
        tc.follow('^Search')
        result = b.driver.execute_script("""
          var root = document.createElement('div');
          root.append('Match before MATCH. ');
          var emphasis = document.createElement('em');
          emphasis.textContent = 'match inside';
          root.append(emphasis);
          root.append(' match after');
          jQuery(root).highlightText('match', 'searchword0');
          return Array.from(root.querySelectorAll('.searchword0'),
                            function(el) { return el.textContent; });
        """)
        self.assertEqual(['Match', 'MATCH', 'match', 'match'], result)


class TestSearchHighlightMultipleClasses(FunctionalTestCaseSetup):
    def runTest(self):
        """Repeated calls with consecutive class names do not nest spans."""
        tc.go(self._tester.url + '/search')
        result = b.driver.execute_script("""
            const root = document.createElement("div");
            root.innerHTML = `
              <em class="other accent   match more">Hit</em>
              <em class="match accent">Hit</em>
              <em class="accent other match">Hit</em>
              <em>Hit</em>`;
            const target = jQuery(root);
            target.highlightText("Hit", "accent match")
                  .highlightText("Hit", "accent match");
            return Array.from(root.children,
                el => el.querySelectorAll("span.accent.match").length);
        """)
        self.assertEqual([0, 1, 1, 1], result)


class TestNativeSearch(FunctionalTestCaseSetup):
    def runTest(self):
        """Search filters and highlighting work without jQuery."""
        tc.go(self._tester.url + '/search')
        states = b.driver.execute_async_script("""
            const [src, done] = arguments;
            const frame = document.createElement('iframe');
            frame.src = 'about:blank#/mixedcase/i';
            frame.addEventListener('load', checkSearch, {once: true});
            document.body.append(frame);
            function checkSearch() {
                const doc = frame.contentDocument;
                const win = frame.contentWindow;
                doc.body.innerHTML = `
                  <form id="fullsearch">
                    <div class="filters">
                      <input type="checkbox" id="first" checked>
                      <label for="first">A</label>
                      <input type="checkbox" id="second" checked>
                      <label for="second">B</label>
                    </div>
                  </form>
                  <div class="searchable">MixedCase <em>mixedcase</em>
                    <button>MixedCase</button><textarea>MixedCase</textarea>
                  </div>`;
                const script = doc.createElement('script');
                script.src = src;
                script.onerror = () => { frame.remove(); done('load failed'); };
                script.onload = () => {
                    try {
                        const [a, b] = doc.querySelectorAll('input');
                        const states = [typeof win.jQuery,
                            Array.from(doc.querySelectorAll('.searchword0'),
                                       el => el.textContent)];
                        const label = doc.querySelector('label');
                        label.dispatchEvent(new win.MouseEvent('click', {
                            bubbles: true, cancelable: true, altKey: true
                        }));
                        states.push([a.checked, b.checked]);
                        b.dispatchEvent(new win.MouseEvent('click', {
                            bubbles: true, cancelable: true, metaKey: true
                        }));
                        states.push([a.checked, b.checked]);
                        a.click();
                        states.push([a.checked, b.checked]);
                        done(states);
                    } finally {
                        frame.remove();
                    }
                };
                doc.head.append(script);
            }
        """, self._tester.url + '/chrome/common/js/search.js')
        self.assertEqual(['undefined', ['MixedCase', 'mixedcase'],
                          [True, False], [False, True], [True, True]], states)


def functionalSuite(suite=None):
    if not suite:
        import trac.tests.functional
        suite = trac.tests.functional.functionalSuite()
    suite.addTest(TestSearchHighlightMultipleClasses())
    suite.addTest(TestNativeSearch())
    suite.addTest(TestSearchFilterSelection())
    suite.addTest(TestSearchExcerptHistory())
    suite.addTest(TestSearchHighlightQuery())
    suite.addTest(TestSearchHighlightMixedChildren())
    suite.addTest(TestWikiSearchAnchor())
    return suite

test_suite = functionalSuite

if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
