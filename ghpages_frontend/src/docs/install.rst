インストール手順
============================

Ubuntu の仮想マシンで、配布 wheel から Trac を新規導入する手順です。
構成例は SQLite、単一の Trac プロジェクト、systemd です。
本家 Trac 1.6.x の環境を引き継ぐ場合は `本家の Trac 1.6.x から引っ越してくる <migration-1.6.html>`__、
フォーク版を更新する場合は `アップグレード手順 <upgrade.html>`__ を参照してください。

この標準構成では検索はログインした利用者に限り、MCP は既定で無効のままにします。
必要な場合は、導入後に `MCP の運用ガイド <mcp.html>`__ または
`未ログイン検索の運用ガイド <public-search.html>`__ を参照してください。

動作環境と準備
----------------------------

- trac moon 1.8.0 以降には、標準の ``compression.zstd`` が利用できる Python 3.14 以上が必要です。ここでは Python 3.14 を uv で導入します。
  Ubuntu 24.04 などで標準の Python が 3.12 以下でも、OS の Python はそのまま使えます。
- サービス用 OS ユーザー ``trac`` をホームディレクトリ ``/home/trac`` 付きで用意します。
  uv の導入、wheel のインストール、Trac の管理コマンドはすべてこのユーザーで実行します。
  systemd とリバースプロキシの設定は OS 管理者が行います。
- `GitHub Releases <https://github.com/updateit-co-jp/editroom-tracmoon/releases>`__ から対象の wheel を取得し、
  ``trac`` ユーザーが読める場所に置きます。日付付き開発版のファイル名には ``.devYYYYMMDD`` が入ります。

uv と wheel をインストールする
------------------------------------------------------

`uv の公式手順 <https://docs.astral.sh/uv/getting-started/installation/>`__ に沿って ``trac`` ユーザーで uv を導入し、
``uv --version`` で確認します。以降はそのユーザーで実行してください。
wheel のパスは実際のダウンロード先とファイル名に置き換えます。

.. code-block::

   mkdir -p ~/udi-custom-trac
   cd ~/udi-custom-trac
   uv python install 3.14
   uv venv --no-project --python 3.14 --managed-python .venv
   .venv/bin/python -I -c "from compression import zstd; assert zstd.decompress(zstd.compress(b'trac')) == b'trac'"
   uv pip install --python .venv/bin/python "/path/to/trac-X.Y.Z-py3-none-any.whl[markdown]" Babel
   uv run --no-project python --version
   uv run --no-project tracd --version

このディレクトリには実行用の ``.venv`` を置きます。以降の ``uv run --no-project`` は
別の仮想環境を有効にしていない状態でここから実行し、wheel を導入した ``.venv`` を使います。
上の zstd 検査に失敗した場合は導入を中止し、libzstd 対応の Python で仮想環境を作り直します。
Python のバージョン番号だけではこの任意モジュールの有無は判定できません。
Babel は Trac の日本語表示に必要です。
地域名のタイムゾーン（``Asia/Tokyo`` など）に必要な pytz は、Trac wheel の必須依存として自動的に導入されます。
wheel のパスに付けた ``[markdown]`` は、チケットの説明・コメントを Markdown でも編集できるようにする
オプションで、``markdown-it-py`` を同じ仮想環境に入れます。
Markdown 用の ``trac.ini`` 設定は不要で、``markdown-it-py`` があれば Markdown モードが有効になります。
Trac Wiki 形式だけで使う場合は ``[markdown]`` を外しても動作します。
PostgreSQL や MySQL を使う場合は、対応する Python ドライバーも同じ仮想環境に入れます。

ネットワークに出られない VM に導入する
------------------------------------------------------

オンラインの手順に代えて、VM と同じ Ubuntu のバージョン・CPU アーキテクチャのマシンで
uv、Python 本体、依存パッケージを含む wheel 一式を用意します。ここでは両方で同じ
Python 3.14 を使い、SQLite、Markdown、日本語表示、後述の認証ファイルに対応させます。
OS 側の依存パッケージ（認証ファイルを作る場合の ``apache2-utils`` など）は別途用意してください。

.. note::

   通常の wheel は Trac 本体だけを含み、依存パッケージはインストール時に取得されます。
   Release には、依存パッケージを ``uv.lock`` の版に完全に固定して同梱したバンドル版
   ``trac-bundle-<版>-linux-cp314.zip`` も添付されます。Python 3.14 と uv を準備すれば、
   ``uv pip install --offline --no-cache --no-index --find-links ./wheels`` で
   どの環境にも同じ版の依存を導入できます。対象は標準 CPython 3.14 の Linux で、
   glibc 2.17 以上の x86_64 と glibc 2.28 以上の aarch64 です。
   Python 本体と uv は同梱しません。zip に含まれる ``README.txt`` に手順があります。

   バンドル版を使う場合は、以下の「接続できるマシン」での準備のうち ``pip download`` を省けます。
   ``uv`` と Python 本体の持ち込みは、引き続き必要です。

**接続できるマシン** では、uv を導入し、取得済みの Trac の wheel を指定します。
``~/offline`` がまだ存在しない状態で実行してください。`uv venv --seed <https://docs.astral.sh/uv/reference/cli/#uv-venv>`__ で
pip を含む準備用の仮想環境を作り、
`pip download <https://pip.pypa.io/en/stable/cli/pip_download/>`__ で wheel を集めます。

.. code-block:: sh

   (
     set -eu
     wheel=/path/to/trac-X.Y.Z-py3-none-any.whl
     mkdir ~/offline
     mkdir ~/offline/bin ~/offline/wheelhouse
     cp -L "$(command -v uv)" ~/offline/bin/uv
     uv python install 3.14
     prep=$(mktemp -d)
     uv venv --no-project --python 3.14 --managed-python --seed "$prep"
     "$prep/bin/python" -m pip download --only-binary=:all: -d ~/offline/wheelhouse \
         "${wheel}[markdown]" Babel passlib 'bcrypt<4.1.0'
     base=$("$prep/bin/python" -c 'import os, sys; print(os.path.realpath(sys.base_prefix))')
     cp -a "$base" ~/offline/python
   )

別の DB ドライバーやプラグインも使う場合は、準備時の ``pip download`` と VM 側の
``uv pip install`` の両方に追加してください。対応する wheel が揃わない場合は
準備段階でエラーになります。持ち込むのは仮想環境ではなく ``~/offline`` ディレクトリ全体です。
実行権限とシンボリックリンクを保ったまま VM の ``trac`` ユーザーのホームにコピーします。

**VM** では、実際の wheel のファイル名に置き換え、新しい仮想環境にインストールします。

.. code-block:: sh

   export PATH="$HOME/offline/bin:$PATH"
   export UV_OFFLINE=true UV_PYTHON_DOWNLOADS=never
   mkdir -p ~/udi-custom-trac
   cd ~/udi-custom-trac
   uv venv --no-project --python "$HOME/offline/python/bin/python3.14" .venv
   .venv/bin/python -I -c "from compression import zstd; assert zstd.decompress(zstd.compress(b'trac')) == b'trac'"
   uv pip install --python .venv/bin/python --no-index --find-links ~/offline/wheelhouse \
       "$HOME/offline/wheelhouse/trac-X.Y.Z-py3-none-any.whl[markdown]" Babel passlib 'bcrypt<4.1.0'
   uv pip check --python .venv/bin/python
   uv run --no-project tracd --version

このシェルでは uv の通信と Python の自動取得を無効にしています。
``~/offline/bin`` と ``~/offline/python`` は導入後も移動・削除しないでください。
systemd の ``ExecStart`` には、持ち込んだ uv のパス（例：``/home/trac/offline/bin/uv``）を指定します。

Trac プロジェクトを作成する
------------------------------------------------------

プロジェクトデータを ``~/udi-custom-trac/project`` に作る例です。

.. code-block::

   uv run --no-project trac-admin "$PWD/project" initenv "開発プロジェクト" "sqlite:db/trac.db"
   uv run --no-project trac-admin "$PWD/project" permission add admin TRAC_ADMIN
   uv run --no-project trac-admin "$PWD/project" permission add authenticated SEARCH_VIEW
   uv run --no-project trac-admin "$PWD/project" permission remove anonymous SEARCH_VIEW

新規プロジェクトの初期権限では未ログインでも検索できます。この例では、ログイン済みユーザーの検索を
維持したうえで、未ログインに付く検索権限だけを外しています。Wiki・チケット等の閲覧権限とは別です。

既定の表示言語を日本語にする場合は、``project/conf/trac.ini`` の ``[trac]`` に ``default_language = ja`` を設定します。

``admin`` は次に作成する Trac のログイン名です。認証ファイルを使う例では、
OS 管理者が Ubuntu の ``apache2-utils`` を導入し、``trac`` ユーザーで以下を実行します。
オフライン手順では ``passlib`` と ``bcrypt`` を導入済みなので、1 行目の ``uv pip install`` は不要です。

.. code-block::

   uv pip install --python .venv/bin/python passlib 'bcrypt<4.1.0'
   (umask 077; htpasswd -cB -C 10 "$PWD/htpasswd" admin)

``-c`` は認証ファイルを新規作成する初回だけ指定します。既存ファイルへのユーザー追加には
``htpasswd -B -C 10`` を使います。公開前に、管理者のログインと匿名ユーザーの権限を確認してください。

Markdown モードが使える状態か、次のコマンドで確認できます。
エラーなく終了すれば ``markdown-it-py`` が入っています。

.. code-block:: sh

   uv run --no-project python -c "import markdown_it"

最初は VM 内で ``tracd`` を起動して応答を確認できます。次のコマンドを実行し、
別の端末から ``http://127.0.0.1:8000/`` の表示を確認したら Ctrl+C で停止します。

.. code-block:: sh

   uv run --no-project tracd --hostname 127.0.0.1 --port 8000 --single-env "$PWD/project"

.. _attachment-storage:

添付の保存設定
----------------------------

設定対象は各プロジェクトの ``conf/trac.ini`` の既存の ``[attachment]`` セクションです。
trac moon 1.8.0 以降で使用できます。この例は既定値です。

.. code-block:: ini

   [attachment]
   compression_enabled = true
   compression_level = 1
   compression_ignore_extensions = .zst,.zstd,.zip,.gz,.gzip,.tgz,.bz2,.tbz,.tbz2,.xz,.txz,.tzst,.7z,.rar,.lz4,.lzma,.br,.z,.svgz,.jar,.war,.apk,.epub,.docx,.docm,.xlsx,.xlsm,.pptx,.pptm,.odt,.ods,.odp,.webp,.avif,.heic,.heif,.mp3,.aac,.m4a,.ogg,.opus,.flac,.mp4,.m4v,.mov,.webm,.mkv

未設定でも有効です。新規添付・同名置換を未圧縮にするには ``compression_enabled = false`` とします。
無効にしても圧縮済みの添付は読めます。レベルは圧縮率の百分率ではなく整数です。
独自プラグイン等が ``Attachment.path`` を直接開く、物理ファイルサイズを取得する、
またはそのパスを外部Webサーバーへ渡す場合は注意が必要です。圧縮済み添付の ``Attachment.path`` は
内部の圧縮済み実体を指します。元内容には ``Attachment.open()``、元サイズには ``Attachment.size`` を使い、
導入前に適合性を確認してください。
``attachment`` テーブルを SQL で直接変更したり、添付ファイルを直接移動・削除したりするプラグインやスクリプトは、
圧縮済み添付には使えません。対応が切れ、添付を開けなくなるか、圧縮されたままのデータを配信するおそれがあります。
``Attachment.move()``、``reparent_all()``、``delete()`` を使ってください。
``Attachment.insert()`` に渡す ``size`` は、ストリームの現在位置から読み取れるバイト数と一致させてください。
一致しない場合（``None`` や ``0`` による省略を含む）は、圧縮の有無にかかわらず登録を拒否します。
対応までは新規圧縮を無効化できます（圧縮済みの添付は設定だけでは旧形式に戻りません）。
``1`` ～ ``22`` のうち、実行環境の zstd がサポートする整数を指定します。
通常は ``1`` を使い、高くする前に保存時間とメモリを測定してください。
除外リストを指定すると既定リストを置き換えます。カンマ区切り・大文字小文字を区別しない末尾一致で、
例として ``.gz`` は ``archive.tar.GZ`` にも一致します。明示的な空値は「拡張子による除外なし」です。
除外対象は元の内容を保存し、除外外でも容量が減らない添付は未圧縮のままです。
設定変更だけでは過去の添付を変換したり圧縮し直したりしません。
添付本体はファイルとして保存し、SQLite などの DB には管理情報だけを保存します。
圧縮済み添付のダウンロードでは X-Sendfile を使わず、内容を検証して、展開済みの一時ファイルから返します。
通常は添付の保存先に一時ファイルを作ります。読み取り専用マウントや書込み権限がないために作れない場合だけ、
Python の一時ディレクトリ（サービスの ``TMPDIR`` 等で指定）を使います。元の添付の読取り権限は必要です。
一時ファイルの作成先には、同時に読み出す添付の展開後サイズの合計分の空き容量を確保してください。
読み取り専用で運用する場合は、サービス専用で十分な容量のある一時ディレクトリを指定してください。
容量不足や検証エラーでは別の保存先へ切り替えません。
POSIX 環境でハードリンクが使えないファイルシステムでは、圧縮済み添付を未圧縮でオンライン置換できない場合があります。
その場合はサービスを停止して、`既存添付の移行手順 <upgrade.html#attachment-migration>`__ に沿って先に未圧縮へ変換します。

Markdown モードを使う
------------------------------------------------------

``markdown-it-py`` が入っていれば、チケットの説明とコメントの編集欄の上に
「Trac Wiki」と「Markdown」の切り替えボタンが表示されます。
どちらで書いても、Trac は Trac Wiki 形式で保存します。
``markdown-it-py`` がない環境では、ボタンは表示されず、Markdown では編集できません。
あとから有効にするには、``trac`` ユーザーで次を実行し、OS 管理者が ``sudo systemctl restart trac.service`` で再起動します。

.. code-block:: sh

   uv pip install --python .venv/bin/python "markdown-it-py>=3.0"

書き方と変換の制限は、プロジェクトの Wiki ページ ``MarkdownFormatting/ja`` に載っています。
手順に沿って新規に作ったプロジェクトには、最初からこのページが入っています。

systemd daemon を使ってtracの稼働を監理する
------------------------------------------------------

uv、Python、仮想環境は ``trac`` ユーザーのホームディレクトリにあります。
systemd のシステムサービスに ``User=trac`` と ``WorkingDirectory`` を指定すると、
Trac はこのユーザーの仮想環境で動作し、OS 管理者は ``trac`` ユーザーに切り替えずに
``sudo systemctl`` で起動・停止・再起動できます。

OS 管理者が ``/etc/systemd/system/trac.service`` を作成します。
``ExecStart`` の uv のパスは、``trac`` ユーザーで実行した ``command -v uv`` の結果に合わせてください。
``--basic-auth`` の先頭の ``project`` は Trac のデータディレクトリ名です。

.. code-block::

   [Unit]
   Description=trac moon
   After=network.target

   [Service]
   Type=simple
   User=trac
   WorkingDirectory=/home/trac/udi-custom-trac
   ExecStart=/home/trac/.local/bin/uv run --no-project --no-python-downloads tracd --hostname 127.0.0.1 --port 8000 --single-env --basic-auth=project,/home/trac/udi-custom-trac/htpasswd,Trac /home/trac/udi-custom-trac/project
   Restart=on-failure

   [Install]
   WantedBy=multi-user.target

ユニットを読み込み、今すぐ起動するとともに OS 起動時の自動起動を有効にします。

.. code-block::

   sudo systemctl daemon-reload
   sudo systemctl enable --now trac.service

日常の運用には次のコマンドを使います。

.. code-block:: sh

   sudo systemctl start trac.service     # 起動
   sudo systemctl stop trac.service      # 停止
   sudo systemctl restart trac.service   # 再起動
   sudo systemctl status trac.service
   sudo journalctl -u trac.service -n 50

``trac.service`` を編集したときは ``sudo systemctl daemon-reload`` の後に再起動します。
``trac.ini`` の変更を反映する場合は ``sudo systemctl restart trac.service`` を実行します。

HTTPS で公開する
--------------------------------

`HTTPS 公開ガイド <https.html>`__ で、Apache2 を介する構成と ``tracd`` だけで公開する構成を説明します。

ソースから開発・ビルドする
------------------------------------------------------

`リポジトリの README <https://github.com/updateit-co-jp/editroom-tracmoon/blob/main/README.rst>`__ を参照してください。
