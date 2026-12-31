trac moon
=========

 trac moon は、本家 Trac をフォークし `アップデイティット株式会社 <https://www.updateit.co.jp>`_ が開発・保守をしているカスタム版です。

チケット管理、Wiki、Git / Subversion のリポジトリ連携という Trac の機能はそのままに、
弊社で使いたい機能を追加したり、セキュリティ対策を追加したりしています。

公式サイト: https://updateit-co-jp.github.io/editroom-tracmoon/

本家 Trac とは別の配布物です。本家の情報は https://trac.edgewall.org/ を参照してください。

フォークの経緯
--------------

このフォークは、本家 Trac 1.6 系の利用を続ける中で見つかったセキュリティ上の問題に自分たちで対応し、必要な修正や開発を本家のリリースを待たずに進めるために始めました。 

* 基点は本家 Trac 1.7.1dev 系のコミット ``fe3d8439f`` （2026-11-14）です。
* 2026-11-27 からフォーク独自の変更を加えています（基点以降で 120 コミット（マージを含む））。
* ``setup.cfg`` の版は ``1.8.0`` です。タグを使わないビルドの版は ``1.8.0.dev0`` になります。
  配布版の決め方は「バージョンと入手」の節を参照してください。

本家との主な違い
----------------

弊社が社内で活用することを主目的とし、必要な改善を実施しております。

- 動作には標準の ``compression.zstd`` を備えた Python 3.14 以上が必要です。
- 開発環境と実行環境に ``uv`` を導入しています。
- pypl への publish はしません。
- リリースバイナリ(whl) にオフライン用バンドル版も用意しています。
- `trac-mcp <doc/trac-mcp.md>`_ を用意しました。
- 基本的に、ほぼすべての改善はAI(Codex/Claude Code)などに任せています。

バージョンと入手
----------------

リリースは Git タグで管理します。タグの書式と wheel のバージョンは、次のように別のルールです。

* 正式版: タグ ``vX.Y.Z.release`` → wheel のバージョン ``X.Y.Z``
* 開発版: タグ ``vX.Y.Z-dev-YYYYMMDD`` → wheel のバージョン ``X.Y.Z.devYYYYMMDD``

タグの ``-dev-`` は wheel では ``.dev`` に変換されます。タグ名から wheel の版を推測せず、
リリースワークフローが出力した版を使ってください。

* 開発版はタグを付けるとリリースワークフローが wheel を作り、GitHub Releases にプレリリースとして置きます。
* 正式版はまだ公開していません。
* ``setup.cfg`` の ``version = 1.8.0`` と ``[egg_info] tag_build = .dev0`` は、タグを使わないビルドの版（``1.8.0.dev0``）を決めるものです。リリースワークフローは ``tag_build`` を削除し、タグから版を設定するため、配布版には使われません。

ライセンス
----------

本フォークは本家と同じく **Modified BSD License** で配布します（ ``COPYING`` を参照）。

著作権表示は次のとおりです。

.. code-block:: text

   Copyright (C) 2003-2026 Edgewall Software
   Copyright (c) 2026 update it, Inc.
   All rights reserved.

本家の著作権表示（Edgewall Software）は変更せず、update it, Inc. の表示を追加しています。

アップデイティット株式会社は 2006 年設立で、本フォークの開発には 2026 年から参画しています。
再配布や改変の際は、著作権表示・条件・免責の文言を保持し、著作権者の名前を推奨や宣伝に使わないでください。

依存パッケージは、それぞれ独自のライセンスで配布されています。詳細は ``uv.lock`` と各パッケージの配布物を確認してください。
なお、これは一般的な案内であり、法的な助言ではありません。

インストール
------------

インストール手順は ``INSTALL.rst`` を参照してください。アップグレードは ``UPGRADE.rst`` を参照してください。

開発者向けのビルドとテストは次のとおりです。

.. code-block:: console

   $ uv sync --no-install-project
   $ make PYTHON="uv run --no-sync python" compile
   $ uv sync
   $ make PYTHON="uv run python" unit-test     # 単体テスト
   $ make PYTHON="uv run python" wheel         # 翻訳込みの wheel を dist/ に生成

ブラウザテストは ``make functional-test`` 、両方は ``make test`` です。

開発環境の作成例は次のとおりです。

.. code-block:: console

   $ mkdir -p ./temp
   $ uv run trac-admin ./temp/test-env initenv
   $ make server env=./temp/test-env port=8000

日本語で新規セットアップするには、初期設定ファイル（例 ``./temp/ja.ini``）
に次の内容を記入します。

.. code-block:: ini

   [trac]
   default_language = ja

そのファイルを指定して環境を作成します。

.. code-block:: console

   $ uv run trac-admin ./temp/test-env-ja initenv "プロジェクト名" sqlite:db/trac.db --config=./temp/ja.ini

Wiki のトップページ、練習ページ、利用ガイドなどが日本語で作成されます（日本語版が同梱されていないリファレンスは英語で利用できます）。


貢献
----

変更は本リポジトリ（ ``github.com:updateit-co-jp/editroom-tracmoon`` ）に対して行います。
本家 Trac へのプルリクエストは行いません。

EDITROOM シリーズ
-----------------

アップデイティット株式会社（update it, Inc.）がメンテナンスする OSS です。

* **trac moon** （このリポジトリ）: `公式ページ <https://updateit-co-jp.github.io/editroom-tracmoon/>`__
* `editroom-subclipse <https://github.com/updateit-co-jp/editroom-subclipse>`__: Eclipse 用の Subversion プラグイン（ `公式ページ <https://updateit-co-jp.github.io/editroom-subclipse/>`__ ）
* `MC-Chappy <https://github.com/updateit-co-jp/editroom-mc-chappy>`__: Eclipse から OpenAI Codex を使うプラグイン（ `公式ページ <https://updateit-co-jp.github.io/editroom-mc-chappy/>`__ ）

本家 Trac
---------

* Web サイト: https://trac.edgewall.org/
* 本家のリリース情報と Wiki は本家サイトを参照してください。
