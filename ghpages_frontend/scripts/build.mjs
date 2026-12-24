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
import { dirname, join, relative, resolve } from 'node:path';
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

// Japanese guides built from reStructuredText in src/docs/.
// `title` is the page heading on the site; the RST title is not used.
// `nav` is the short label for the header menu, `summary` the card text on
// the top page. `primary` guides stay in the header; the others go into the
// dropdown menu.
const rstPages = [
  {
    source: 'ghpages_frontend/src/docs/install.rst',
    output: 'install.html',
    title: 'インストール手順',
    nav: 'インストール',
    primary: true,
    summary: 'VM に uv と wheel で新規導入し、systemd で常時起動するまで。',
  },
  {
    source: 'ghpages_frontend/src/docs/https.rst',
    output: 'https.html',
    title: 'HTTPS で公開する',
    nav: 'HTTPS 公開',
    summary: 'Apache2 を介す構成、tracd 単独の構成のどちらでも HTTPS で公開する。',
  },
  {
    source: 'ghpages_frontend/src/docs/migration-1.6.rst',
    output: 'migration-1.6.html',
    title: '本家の Trac 1.6.x から引っ越してくる',
    nav: '1.6.x 移行',
    primary: true,
    summary: '本家 Trac 1.6.x のデータを、リハーサルと切り戻し手順つきで移す。',
  },
  {
    source: 'ghpages_frontend/src/docs/upgrade.rst',
    output: 'upgrade.html',
    title: 'アップグレード手順',
    nav: 'アップグレード',
    summary: 'バックアップを取ったうえで、フォーク版の新しい wheel に更新する。',
  },
  {
    source: 'ghpages_frontend/src/docs/mcp.rst',
    output: 'mcp.html',
    title: 'MCP を有効化して運用する',
    nav: 'MCP',
    summary: 'HTTPS と既存の本人認証を使い、読み取り専用 MCP を必要な環境だけで有効にする。',
    optional: true,
  },
  {
    source: 'ghpages_frontend/src/docs/public-search.rst',
    output: 'public-search.html',
    title: '未ログイン検索を公開する',
    nav: '未ログイン検索',
    summary: '検索を公開する場合に、対象・閲覧権限・運用上の制限を設定する。',
    optional: true,
  },
  {
    source: 'ghpages_frontend/src/docs/svn-ticket-comments.rst',
    output: 'svn-ticket-comments.html',
    title: 'SVN コミットからチケットにリビジョンを自動追記する',
    nav: 'SVN 自動追記',
    summary: 'コミット先頭のチケット番号を使い、リビジョンをコメントに追記する Trac Moon 独自機能。',
    optional: true,
  },
];

// Pages written directly as templates.
const templatePages = [
  { template: 'index.njk', output: 'index.html', title: '概要・ダウンロード' },
];

const site = {
  name: 'trac moon',
  tagline: '課題もWikiも、ひとつの場所で',
  // Absolute, because link previews do not resolve relative image URLs.
  url: 'https://updateit-co-jp.github.io/editroom-tracmoon/',
  description: 'update it, Inc. の Trac フォーク版。チケット管理・Wiki・Git / Subversion 連携を、uv と wheel で導入できる形で配布します。',
  repoUrl: 'https://github.com/updateit-co-jp/editroom-tracmoon',
  releasesUrl: 'https://github.com/updateit-co-jp/editroom-tracmoon/releases',
  guides: rstPages,
  secondaryOutputs: rstPages.filter((page) => !page.primary).map((page) => page.output),
  setupGuides: rstPages.filter((page) => !page.optional),
  optionalGuides: rstPages.filter((page) => page.optional),
  // Update these together with each release; the top page shows them.
  release: {
    tag: 'v1.8.0-dev-20261224',
    date: '2026-12-24',
    version: '1.8.0.dev20261224',
    kind: '開発版（Pre-release）',
  },
};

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

  const rendered = renderRst(rstPages.map((p) => join(repoRoot, p.source)));

  for (const page of rstPages) {
    const key = join(repoRoot, page.source);
    const html = env.render('page.njk', {
      site,
      page: { title: page.title, output: page.output, source: page.source, description: page.summary },
      body: rendered[key].body,
    });
    writeFileSync(join(distDir, page.output), html, 'utf-8');
  }

  for (const page of templatePages) {
    const html = env.render(page.template, {
      site,
      page: { title: page.title, output: page.output },
    });
    writeFileSync(join(distDir, page.output), html, 'utf-8');
  }

  cpSync(join(srcDir, 'static'), distDir, { recursive: true });
  const artworkDir = join(repoRoot, 'trac', 'htdocs');
  cpSync(join(artworkDir, 'tracmoon_logo.svg'), join(distDir, 'tracmoon_logo.svg'));
  cpSync(join(artworkDir, 'tracmoon_favicon.svg'), join(distDir, 'favicon.svg'));
  cpSync(join(artworkDir, 'tracmoon_favicon_dark.svg'), join(distDir, 'favicon-dark.svg'));

  // Keep GitHub Pages from running Jekyll over the output.
  writeFileSync(join(distDir, '.nojekyll'), '');

  const outputs = [...rstPages, ...templatePages].map((p) => p.output);
  console.log(`built ${outputs.length} pages into ${relative(siteRoot, distDir)}/: ${outputs.join(', ')}`);
}

try {
  main();
} catch (err) {
  console.error(err.message);
  process.exit(1);
}
