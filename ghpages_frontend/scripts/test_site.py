"""Regression checks for the built GitHub Pages site. Run via pnpm test."""

from collections import Counter
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urljoin, urlsplit


ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'src' / 'docs'
DIST = ROOT / 'dist'
PUBLIC = 'https://updateit-co-jp.github.io/editroom-tracmoon/'


class Page(HTMLParser):

    def __init__(self, path):
        super().__init__()
        self.nodes = []
        self.ids = []
        self.headings = []
        self.doc_tags = Counter()
        self.doc_links = []
        self.examples = []
        self._example = None
        self._article = False
        self._heading = False
        self._heading_text = []
        self.feed(path.read_text(encoding='utf-8'))
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.nodes.append((tag, attrs))
        if attrs.get('id'):
            self.ids.append(attrs['id'])
        if tag == 'article':
            self._article = True
        if self._article:
            self.doc_tags[tag] += 1
            if tag == 'pre':
                self._example = []
            if tag == 'a':
                self.doc_links.append(attrs['href'])
        if re.fullmatch(r'h[1-6]', tag):
            self._heading = True
            self._heading_text = []

    def handle_data(self, data):
        if self._example is not None:
            self._example.append(data)
        if self._heading:
            self._heading_text.append(data)

    def handle_endtag(self, tag):
        if tag == 'pre' and self._example is not None:
            self.examples.append(''.join(self._example))
            self._example = None
        if tag == 'article':
            self._article = False
        if self._heading and re.fullmatch(r'h[1-6]', tag):
            self.headings.append(''.join(self._heading_text).strip())
            self._heading = False

    def select(self, tag, **attrs):
        return [node for t, node in self.nodes if t == tag and
                all(node.get(k) == v for k, v in attrs.items())]


class BilingualSiteTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.pages = {p.relative_to(DIST).as_posix(): Page(p)
                     for p in DIST.rglob('*.html')}
        cls.guides = {p.stem for p in DOCS.glob('*.rst')}

    def test_reviewed_japanese_source_digests(self):
        # A change to Japanese prose can leave structure, links and examples
        # intact. Require a translator to review such changes explicitly.
        revisions = json.loads((DOCS / 'en' / 'ja-source-digests.json').read_text())
        sources = [ROOT / 'src/templates/index.njk', *DOCS.glob('*.rst')]
        current = {p.relative_to(ROOT).as_posix(): sha256(
            p.read_bytes().replace(b'\r\n', b'\n')).hexdigest() for p in sources}
        self.assertEqual(current, revisions, 'Review the Japanese edits against '
                         'the English text, then update the verified digest(s).')

    def test_every_source_has_a_translation_and_route(self):
        self.assertTrue(self.guides)
        self.assertEqual(self.guides, {p.stem for p in (DOCS / 'en').glob('*.rst')})
        self.assertEqual(set(self.pages),
                         {prefix + stem + '.html' for stem in self.guides | {'index'}
                          for prefix in ('', 'en/')})

    def test_switch_and_discovery_match_each_page(self):
        for key, p in self.pages.items():
            with self.subTest(page=key):
                name = key.removeprefix('en/')
                en = name != key
                lang, other = ('en', 'ja') if en else ('ja', 'en')
                slug = '' if name == 'index.html' else name
                ja_url, en_url = PUBLIC + slug, PUBLIC + 'en/' + slug
                self_url = en_url if en else ja_url
                self.assertEqual(len(p.select('html', lang=lang)), 1)
                self.assertEqual(len(p.select('link', rel='canonical', href=self_url)), 1)
                self.assertEqual(len(p.select('meta', property='og:url', content=self_url)), 1)
                for code, href in [('en', en_url), ('ja', ja_url), ('x-default', ja_url)]:
                    self.assertEqual(len(p.select('link', rel='alternate', hreflang=code, href=href)), 1)
                [switch] = p.select('a', hreflang=other, lang=other)
                self.assertEqual(urljoin(PUBLIC + key, switch['href']),
                                 PUBLIC + ('' if en else 'en/') + name)
                [image] = p.select('meta', property='og:image')
                self.assertEqual(image['content'], PUBLIC + ('banner-en.png' if en else 'banner.png'))

    def test_all_local_resources_and_fragments_exist(self):
        for key, p in self.pages.items():
            with self.subTest(page=key):
                self.assertEqual(len(set(p.ids)), len(p.ids))
            for tag, node in p.nodes:
                refs = [node[k] for k in ('src', 'href') if k in node]
                if node.get('property') == 'og:image':
                    refs.append(node['content'])
                for ref in refs:
                    with self.subTest(page=key, ref=ref):
                        absolute = urljoin(PUBLIC + key, ref)
                        u = urlsplit(absolute)
                        if not absolute.startswith(PUBLIC):
                            # Other EDITROOM project sites share this origin.
                            if not urlsplit(ref).netloc:
                                self.fail(f'{ref} escaped the project directory')
                            continue
                        rel = unquote(u.path.removeprefix(urlsplit(PUBLIC).path))
                        if not rel or rel.endswith('/'):
                            rel += 'index.html'
                        self.assertTrue((DIST / rel).is_file(), rel)
                        if u.fragment and rel in self.pages:
                            self.assertIn(unquote(u.fragment), self.pages[rel].ids)

    def test_guide_structure_and_destinations_match_the_japanese_source(self):
        for stem in self.guides:
            with self.subTest(guide=stem):
                ja = self.pages[stem + '.html']
                en = self.pages['en/' + stem + '.html']
                # Text can be reflowed in translation; examples, cautions,
                # steps and link targets must not disappear.
                for tag in ('section', 'pre', 'aside', 'li', 'table', 'h2', 'h3'):
                    self.assertEqual(en.doc_tags[tag], ja.doc_tags[tag], tag)
                self.assertEqual(en.doc_links, ja.doc_links)
                self.assertNotEqual(ja.headings[0], en.headings[0])
                for heading in en.headings:
                    self.assertNotRegex(heading, r'[ぁ-ヿ一-龯]')

    def test_code_examples_preserve_language_independent_lines_in_order(self):
        for stem in self.guides:
            ja = self.pages[stem + '.html'].examples
            en = self.pages['en/' + stem + '.html'].examples
            self.assertEqual(len(ja), len(en), stem)
            for i, (original, translated) in enumerate(zip(ja, en)):
                with self.subTest(guide=stem, example=i + 1):
                    # Japanese comments, messages and sample placeholders may
                    # be translated. Other command/config lines stay verbatim.
                    remaining = iter(translated.splitlines())
                    for line in original.splitlines():
                        if line.strip() and not re.search(r'[ぁ-ヿ一-龯]', line):
                            self.assertIn(line, remaining)

    def test_home_links_release_assets_and_landmarks_match(self):
        ja = self.pages['index.html']
        en = self.pages['en/index.html']
        self.assertEqual(set(ja.ids), set(en.ids))
        def destinations(page):
            return Counter(n['href'] for n in page.select('a')
                           if 'hreflang' not in n and n['href'] not in
                           (PUBLIC, PUBLIC + 'en/'))
        self.assertEqual(destinations(ja), destinations(en))
        downloads = [n['href'] for n in en.select('a') if '/releases/download/' in n['href']]
        self.assertTrue(any(link.endswith('.whl') for link in downloads))
        self.assertTrue(any(link.endswith('.zip') for link in downloads))
        self.assertTrue(en.select('a', href='install.html#attachment-storage'))
        self.assertTrue(en.select('a', href='upgrade.html#attachment-migration'))


if __name__ == '__main__':
    unittest.main()
