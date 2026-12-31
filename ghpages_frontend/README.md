# ghpages_frontend

GitHub Pages に公開する trac moon のダウンロード・インストール案内のソースです。
静的サイトは `scripts/build.mjs` が `dist/` に生成し、`.github/workflows/pages.yml` が GitHub Pages の Actions デプロイで公開します。

## 構成

- `scripts/build.mjs` — ビルドスクリプト（nunjucks でテンプレートを描画）
- `scripts/render_rst.py` — docutils で reStructuredText を HTML に変換
- `src/docs/` — 日本語のインストール、HTTPS 公開、本家 Trac 1.6.x からの移行、フォーク版のアップグレード手順、任意機能（MCP・未ログイン検索・SVN コミットの自動追記）の運用ガイド
- `src/docs/en/` — 同じファイル名の英訳。日本語版の各ガイドに対応します。
- `src/templates/` — ページのテンプレート（`base.njk`、`page.njk`、`index.njk` と `index.en.njk`）
- `src/static/` — CSS などの静的ファイル（そのまま `dist/` にコピー）
- `artwork/banner.svg` — リンク共有時のサムネイル `src/static/banner.png` の原稿。1280×640 で書き出す。チャットでは中央の正方形だけが表示されることがあるため、文字とマークは中央に置く
- `../trac/htdocs/tracmoon_*.svg` — アプリと共用するロゴとファビコン
- `requirements.txt` — Python 側の依存（docutils）
- `package.json` / `pnpm-lock.yaml` — Node 側の依存（pnpm 管理、nunjucks）

日本語の手順はこのフォークの uv 運用を対象とします。汎用手順とバージョン固有の注意事項は、各ページからリポジトリ直下の `INSTALL.rst` / `UPGRADE.rst`（英語の原文）を参照できます。原文の pip 手順は、このフォークの運用対象ではありません。

## ローカルでのビルド

前提は Node.js 20 以上、pnpm、uv です。

```sh
cd ghpages_frontend
uv python install 3.14
uv venv --python 3.14 --managed-python .venv
uv pip install --python .venv/bin/python -r requirements.txt
pnpm install
PYTHON=.venv/bin/python pnpm build
```

`dist/index.html` をブラウザで開いて確認します。ビルドのたびに `dist/` は作り直されます。

## 英語版と更新時の確認

既存の日本語URLは変更せず、英語版を `dist/en/` に生成します。
日本語を正本として、本文を変更したら同じファイル名の英訳にも反映してください。
トップは `index.njk` と `index.en.njk`、ガイドは `src/docs/<ガイド>.rst` と
`src/docs/en/<ガイド>.rst` が対応します。タイトル・概要・ナビの文言は
`scripts/build.mjs` で定義します。版・日付・リリースタグは日英共通です。
配布先、コマンド、設定例、警告、手順の順序を翻訳元と照合してください。
日本語のREADMEやリリースノートなどに誘導する場合は、英語のリンク文にも明記します。

日本語トップと各日本語RSTを変更すると、`pnpm test` の翻訳確認テストが止まります。
英訳を更新するか、原文を比較して英訳に変更が要らないことを確認したあと、
`ghpages_frontend/` で `sha256sum src/docs/<ガイド>.rst`（トップは `src/templates/index.njk`）を実行し、
該当する値だけを `src/docs/en/ja-source-digests.json` に反映します（改行はLF）。
ハッシュの一致は翻訳の正確さを検証するものではありません。

新規ガイドは双方のRSTとビルドの一覧を同時に追加してください。
同じ言語のガイドへのリンクは相対URLで記述し、他ページから参照する見出しには
翻訳しても変わらない明示アンカーを付けます。英語版は共通のCSS・画像・JSを参照し、
OG画像のみ `artwork/banner-en.svg` → `src/static/banner-en.png` を使います。
次のコマンドは静的サイトを再ビルドし、ページ対応、言語切替、メタデータ、
リンク・アンカー・共有資材、ガイドの構成、リリースのダウンロード先を検査します。

```sh
PYTHON=.venv/bin/python pnpm test
```

ブラウザーで日本語トップと `dist/en/index.html` を開き、個別ガイドの
言語切替、狭い画面でのナビ、コマンド・表の読みやすさも確認してください。

## 公開

- 配信元は **GitHub Actions** に設定します（リポジトリの Settings → Pages → Build and deployment → Source）。
  `gh-pages` ブランチは使いません。
- `main` への push で `ghpages_frontend/**` かワークフローが変わると、`GitHub Pages` ワークフローが
  ビルドしてそのまま配信します。ブランチへの push を伴わないため、`GITHUB_TOKEN` の制限には影響されません。
- `ghpages_frontend/**` と `.github/workflows/pages.yml` だけの変更では、push・プルリクエストともに本体の `build` は起動しません。
- 手動実行は GitHub の Actions 画面から `GitHub Pages` ワークフローの `Run workflow` を使います。
- 反映の確認は Actions の実行結果と公開 URL の両方で行います。
- 公開先: https://updateit-co-jp.github.io/editroom-tracmoon/
