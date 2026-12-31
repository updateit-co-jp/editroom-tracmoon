/* Copyright (c) 2026 update it, Inc. All rights reserved.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Modified BSD License which accompanies this distribution in
 * COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.
 */

// Builds the GitHub Pages site into dist/.
//   1. Converts the repository's reStructuredText documents to HTML bodies
//      with scripts/render_rst.py (docutils).
//   2. Renders the pages with nunjucks templates from src/.
//   3. Copies src/static/ and the shared trac moon artwork to dist/.
//
// The python interpreter can be overridden with the PYTHON environment
// variable (for example PYTHON=.venv/bin/python).

import { spawnSync } from 'node:child_process';
import { cpSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { basename, dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import nunjucks from 'nunjucks';

const here = dirname(fileURLToPath(import.meta.url));
const siteRoot = resolve(here, '..');
const repoRoot = resolve(siteRoot, '..');
const srcDir = join(siteRoot, 'src');
const distDir = join(siteRoot, 'dist');
// A relative path with a directory part (for example .venv/bin/python) is
// resolved from the directory pnpm was started in, not from repoRoot, which is
// the cwd of the python child process.
const pythonEnv = process.env.PYTHON || 'python3';
const python = pythonEnv.includes('/') ? resolve(pythonEnv) : pythonEnv;

// Each guide has matching Japanese and English RST files in src/docs/{,en/}.
// `title` is the page heading on the site; the RST title is not used.
// `nav` is the short label for the header menu, `summary` the card text on
// the top page. `primary` guides stay in the header; the others go into the
// dropdown menu.
const rstPages = [
  {
    source: 'ghpages_frontend/src/docs/install.rst',
    output: 'install.html',
    en: {
      title: 'Installation guide',
      nav: 'Install',
      summary: 'Install with uv and a wheel on a VM, then run Trac as a systemd service.',
    },
    title: 'インストール手順',
    nav: 'インストール',
    primary: true,
    summary: 'VM に uv と wheel で新規導入し、systemd で常時起動するまで。',
  },
  {
    source: 'ghpages_frontend/src/docs/https.rst',
    output: 'https.html',
    en: {
      title: 'Serve Trac over HTTPS',
      nav: 'HTTPS',
      summary: 'Serve HTTPS through Apache2 or directly with tracd.',
    },
    title: 'HTTPS で公開する',
    nav: 'HTTPS 公開',
    summary: 'Apache2 を介す構成、tracd 単独の構成のどちらでも HTTPS で公開する。',
  },
  {
    source: 'ghpages_frontend/src/docs/migration-1.6.rst',
    output: 'migration-1.6.html',
    en: {
      title: 'Migrate from upstream Trac 1.6.x',
      nav: 'Migrate from 1.6.x',
      summary: 'Move an upstream Trac 1.6.x environment, with a rehearsal and a rollback procedure.',
    },
    title: '本家の Trac 1.6.x から引っ越してくる',
    nav: '1.6.x 移行',
    primary: true,
    summary: '本家 Trac 1.6.x のデータを、リハーサルと切り戻し手順つきで移す。',
  },
  {
    source: 'ghpages_frontend/src/docs/upgrade.rst',
    output: 'upgrade.html',
    en: {
      title: 'Upgrade guide',
      nav: 'Upgrade',
      summary: 'Back up your environment and upgrade to a newer wheel of this fork.',
    },
    title: 'アップグレード手順',
    nav: 'アップグレード',
    summary: 'バックアップを取ったうえで、フォーク版の新しい wheel に更新する。',
  },
  {
    source: 'ghpages_frontend/src/docs/mcp.rst',
    output: 'mcp.html',
    en: {
      title: 'Enable and operate MCP',
      nav: 'MCP',
      summary: 'Enable read-only MCP only in the environments that need it, using HTTPS and your existing authentication.',
    },
    title: 'MCP を有効化して運用する',
    nav: 'MCP',
    summary: 'HTTPS と既存の本人認証を使い、読み取り専用 MCP を必要な環境だけで有効にする。',
    optional: true,
  },
  {
    source: 'ghpages_frontend/src/docs/public-search.rst',
    output: 'public-search.html',
    en: {
      title: 'Offer search to signed-out users',
      nav: 'Public search',
      summary: 'Choose what visitors can search, configure view permissions and set operational limits.',
    },
    title: '未ログイン検索を公開する',
    nav: '未ログイン検索',
    summary: '検索を公開する場合に、対象・閲覧権限・運用上の制限を設定する。',
    optional: true,
  },
  {
    source: 'ghpages_frontend/src/docs/svn-ticket-comments.rst',
    output: 'svn-ticket-comments.html',
    en: {
      title: 'Add SVN revision links to ticket comments',
      nav: 'SVN revision comments',
      summary: 'Use the ticket number at the start of an SVN commit message to add a revision link in a comment. This feature is specific to Trac Moon.',
    },
    title: 'SVN コミットからチケットにリビジョンを自動追記する',
    nav: 'SVN 自動追記',
    summary: 'コミット先頭のチケット番号を使い、リビジョンをコメントに追記する Trac Moon 独自機能。',
    optional: true,
  },
];

const site = {
  name: 'trac moon',
  url: 'https://updateit-co-jp.github.io/editroom-tracmoon/',
  repoUrl: 'https://github.com/updateit-co-jp/editroom-tracmoon',
  releasesUrl: 'https://github.com/updateit-co-jp/editroom-tracmoon/releases',
  // Both editions must link to the same release and downloads.
  release: { tag: 'v1.8.0.release', date: '2026-12-31', version: '1.8.0' },
};

const locales = {
  ja: {
    prefix: '', assetPrefix: '', otherPrefix: 'en/', otherLang: 'en', otherLabel: 'English',
    tagline: '課題もWikiも、ひとつの場所で',
    description: 'update it, Inc. の Trac フォーク版。チケット管理・Wiki・Git / Subversion 連携を、uv と wheel で導入できる形で配布します。',
    home: '概要・ダウンロード', template: 'index.njk', releaseKind: '正式版',
    locale: 'ja_JP', otherLocale: 'en_US', banner: 'banner.png',
    skip: '本文へ移動', menu: 'メニュー', navigation: '主要メニュー', features: 'できること',
    more: '各種機能・運用', repo: 'リポジトリ', guideLabel: 'ガイド', guideList: 'ガイド一覧',
  },
  en: {
    prefix: 'en/', assetPrefix: '../', otherPrefix: '../', otherLang: 'ja', otherLabel: '日本語',
    tagline: 'Issues and Wiki, all in one place',
    description: 'The Trac fork maintained by update it, Inc. Use tickets, a Wiki, and Git or Subversion integration, installed with uv and a wheel.',
    home: 'Overview and downloads', template: 'index.en.njk', releaseKind: 'Stable release',
    locale: 'en_US', otherLocale: 'ja_JP', banner: 'banner-en.png',
    skip: 'Skip to content', menu: 'Menu', navigation: 'Main navigation', features: 'Features',
    more: 'Features and operations', repo: 'Repository', guideLabel: 'Guides', guideList: 'Guide index',
  },
};

function localizedSite(lang) {
  const guides = rstPages.map((guide) => lang === 'ja' ? guide : {
    ...guide,
    ...guide.en,
    source: join(dirname(guide.source), 'en', basename(guide.source)),
  });
  return {
    ...site, ...locales[lang], lang, guides,
    release: { ...site.release, kind: locales[lang].releaseKind },
    secondaryOutputs: guides.filter((g) => !g.primary).map((g) => g.output),
    setupGuides: guides.filter((g) => !g.optional),
    optionalGuides: guides.filter((g) => g.optional),
  };
}

function renderRst(sources) {
  const script = join(here, 'render_rst.py');
  const result = spawnSync(python, [script, ...sources], {
    cwd: repoRoot,
    encoding: 'utf-8',
    maxBuffer: 64 * 1024 * 1024,
  });
  if (result.error) {
    throw new Error(`failed to run ${python}: ${result.error.message}`);
  }
  if (result.status !== 0) {
    throw new Error(`render_rst.py failed (exit ${result.status}):\n${result.stderr}`);
  }
  return JSON.parse(result.stdout);
}

function main() {
  rmSync(distDir, { recursive: true, force: true });
  mkdirSync(distDir, { recursive: true });

  const env = nunjucks.configure(join(srcDir, 'templates'), {
    autoescape: true,
    throwOnUndefined: true,
  });

  const editions = Object.keys(locales).map(localizedSite);
  const rendered = renderRst(editions.flatMap((edition) =>
    edition.guides.map((guide) => join(repoRoot, guide.source))));
  let count = 0;
  for (const edition of editions) {
    const destination = join(distDir, edition.prefix);
    mkdirSync(destination, { recursive: true });
    const pages = [{ title: edition.home, output: 'index.html' }, ...edition.guides];
    for (const page of pages) {
      const guide = Boolean(page.source);
      const html = env.render(guide ? 'page.njk' : edition.template, {
        site: edition,
        page: { ...page, description: page.summary || edition.description },
        body: guide ? rendered[join(repoRoot, page.source)].body : '',
      });
      writeFileSync(join(destination, page.output), html, 'utf-8');
      count++;
    }
  }

  cpSync(join(srcDir, 'static'), distDir, { recursive: true });
  const artworkDir = join(repoRoot, 'trac', 'htdocs');
  cpSync(join(artworkDir, 'tracmoon_logo.svg'), join(distDir, 'tracmoon_logo.svg'));
  cpSync(join(artworkDir, 'tracmoon_favicon.svg'), join(distDir, 'favicon.svg'));
  cpSync(join(artworkDir, 'tracmoon_favicon_dark.svg'), join(distDir, 'favicon-dark.svg'));

  // Keep GitHub Pages from running Jekyll over the output.
  writeFileSync(join(distDir, '.nojekyll'), '');

  console.log(`built ${count} pages into ${relative(siteRoot, distDir)}/`);
}

try {
  main();
} catch (err) {
  console.error(err.message);
  process.exit(1);
}
