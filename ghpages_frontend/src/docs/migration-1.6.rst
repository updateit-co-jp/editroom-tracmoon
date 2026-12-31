本家の Trac 1.6.x から引っ越してくる
====================================

このフォークは、本家 Trac 1.6 系の利用を続ける中で見つかったセキュリティ上の問題に自分たちで対応し、
必要な修正や開発を本家のリリースを待たずに進めるために始めました。
このページでは、Edgewall の Trac 1.6.x で運用中のプロジェクトを、チケット番号、Wiki の履歴、
添付ファイル、権限を引き継いでフォーク版の 1.8 系へ移行します。
パスワードは、対応する既存の認証情報を引き継ぐ方法と、移行先で継続利用するユーザーだけを再登録する方法を選べます。
本家 Trac 1.4 系からの直接移行はサポート対象外です。

この移行手順は、MCP や未ログイン検索の公開モードを有効にしません。移行元の権限は引き継ぐため、
すでに未ログインに検索権限がある場合は、移行だけでは閉じません。切り替え前に未ログインで検索できるか確認してください。
移行後の設定変更は `MCP の運用ガイド <mcp.html>`__ と
`未ログイン検索の運用ガイド <public-search.html>`__ に分けています。

このページが想定する構成
------------------------------------------------------

以下の構成で Trac 1.6 が動いていることをベースにします。
差異があれば、ご自身の環境に合わせて調整してください。

- **旧環境**: Ubuntu 22.04、Trac 1.6、Subversion（apt で導入）。
  Trac は OS の Python に直接導入し、Apache と mod_wsgi で公開しています。
  認証は Apache の htpasswd で、データベースは SQLite、プロジェクトは複数です。
- **新環境**: Ubuntu 26.04、trac moon 1.8、Subversion（ソースからビルド）、uv が管理する Python 3.14。
  Trac は ``tracd`` を systemd で常駐させ、Apache はリバースプロキシだけを担当します。

旧環境 → 新環境で変わること
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. list-table::
   :header-rows: 1
   :widths: 14 24 28 34

   * - 項目
     - 旧環境
     - 新環境
     - 移行での影響
   * - OS
     - Ubuntu 22.04
     - Ubuntu 26.04
     - OS 付属の Python、Apache、ライブラリのバージョンがすべて変わります。
       新ホストに必要なパッケージを入れ直します（手順 0）。
   * - Trac
     - Edgewall の Trac 1.6.x
     - trac moon 1.8（wheel で配布）
     - Trac のデータ領域（データベース、Wiki）を更新します（手順 4）。
       旧プラグインは、フォーク版では動かないものがあります。
   * - Python
     - OS の Python に Trac を直接導入（pip で ``dist-packages`` に導入）
     - uv が管理する Python 3.14 と、専用の仮想環境
     - OS の Python に依存しません。Python 本体はホームの外の固定パスに置きます（手順 2）。
   * - 公開方式
     - Apache の mod_wsgi が、Apache の中で Trac を実行
     - ``tracd`` が Trac を実行し、Apache はリバースプロキシだけを担当
     - WSGI スクリプト、mod_wsgi の設定、``/chrome`` の ``Alias`` は持ち込みません（手順 5）。
   * - 認証
     - Apache が htpasswd で認証
     - ``tracd --basic-auth`` が同じ htpasswd で認証
     - レルムを旧環境と同じ値にします。DES crypt など古い形式には ``passlib`` が必要です（手順 5.3）。
   * - 実行ユーザー
     - Apache の実行ユーザーがデータを所有
     - 専用の ``trac`` ユーザーが、systemd 配下で実行
     - データの所有者を ``trac`` に付け替えます（手順 4）。
   * - Subversion
     - apt で導入（Ubuntu 22.04 では 1.14 系）。``svnserve`` は root で実行
     - ソースからビルド（1.15 系）。バージョン別のディレクトリに入れ、``current`` で切り替え。
       ``svnserve`` は専用の ``svn`` ユーザーで実行
     - リポジトリ（FSFS）は ``hotcopy`` で移します（手順 3）。
       ``svnserve`` が専用ユーザーになるため、``trac`` ユーザーをそのグループに加えます（手順 2.2）。
   * - Subversion の Python バインディング
     - apt の ``python3-subversion``\ （OS の Python 向け）
     - uv の Python 向けに別途ビルド
     - バインディングをビルドして、``trac`` の仮想環境から参照できるようにします（手順 2.4）。
   * - 静的ファイル
     - Apache が ``Alias`` で直接配信
     - ``tracd`` が配信
     - 旧環境の ``Alias`` は、移行先に持ち込みません（手順 4、5.2）。
   * - データベース
     - SQLite
     - 同じ（SQLite）
     - スキーマは ``upgrade`` で更新します。データベースの種類は変わりません（手順 4）。
   * - 更新方法
     - OS の Python への pip などによる導入
     - wheel を差し替え、仮想環境を更新
     - 移行後の更新は `アップグレード手順 <upgrade.html>`__ に従います。

.. note::

   このページの手順は、Ubuntu 26.04、Subversion 1.15.0、uv が管理する Python 3.14 の組み合わせで
   移行の試験を行い、確認できた部分を反映しています。

   - **実機で確認済み**: uv のホスト全体への導入、Python の共有置き場、wheel の取得と仮想環境、
     Subversion バインディングのビルドと読み込み、``trac-admin upgrade`` と ``wiki upgrade``、
     systemd 常駐の ``tracd``、Apache のリバースプロキシ経由でのログイン。
   - **未確認**: Subversion バインディングのテスト（``make check-swig-py``）の結果、
     従来の DES crypt 形式のパスワードでのログイン、HTTPS 公開、本番の切替と切り戻し。
     各手順の中で、その旨を示します。

   お使いの構成が異なる場合は、リハーサルで必ず確認してください。

0. 新ホストに必要なパッケージをまとめて入れる
----------------------------------------------

以降の手順で使うパッケージを、新ホストの root で最初にまとめて入れます。
内訳は、取得・Web 用（``curl``、``ca-certificates``、``apache2``、``apache2-utils``、``sqlite3``）、
Subversion のビルド用（``build-essential`` から ``libmagic-dev`` まで）、
Python バインディング用（``swig``、``py3c-dev``）です。
Subversion を使わない場合は、後ろの 2 つのグループを省けます。

.. code-block:: sh

   apt update
   apt install -y curl ca-certificates apache2 apache2-utils sqlite3 \
       build-essential pkg-config libtool \
       libapr1-dev libaprutil1-dev libexpat1-dev libsqlite3-dev zlib1g-dev \
       liblz4-dev libutf8proc-dev libserf-dev libssl-dev libsasl2-dev libmagic-dev \
       swig py3c-dev

1. 移行元を調べる
----------------------------------------------

旧サービスが実際に使用している ``trac-admin`` の場所と Trac 環境ディレクトリを確認します。
環境ディレクトリは ``conf/trac.ini`` がある場所です。パッケージ導入や mod_wsgi の場合は、
サービス定義や Apache の ``TRAC_ENV``、``TRAC_ENV_PARENT_DIR``、``python-home`` の設定も調べます。
以下のパスは実環境に置き換え、旧環境を扱う OS ユーザーで実行してください。

.. code-block:: sh

   old_admin=/opt/trac-1.6/bin/trac-admin
   old_env=/srv/trac/project
   "$old_admin" --version
   "$old_admin" "$old_env" permission list
   "$old_admin" "$old_env" repository list

- ``[trac] database`` と、``[inherit] file`` など継承先の設定を確認します。接続先や SQLite ファイルの位置を控えます。
- 公開 URL、パス接頭辞（例 ``/trac``）、認証方式、ユーザー名、レルム、SMTP、連携ジョブを記録します。
  Apache や LDAP、SSO が認証を担当している場合は、ログイン名が Trac に渡る経路も確認します。
  Apache で認証しているなら、``AuthName``\ （レルム）と ``AuthUserFile`` の場所を控えます。
  レルムを新環境でも同じ値にしないと、ブラウザが保存した認証情報が使われなくなります。
- 管理画面で有効なプラグインとバージョンを控え、``plugins/``、共有プラグイン、テンプレート、ロゴ、
  カスタム CSS、Git・Subversion リポジトリの保管場所を確認します。旧実行環境のパッケージ一覧や設定も保存します。
  **Python 2 や Genshi 向けの古いプラグインは、フォーク版では動きません。** jQuery と jQuery UI も同梱していないため、
  これらを使うプラグインや ``site_head.html`` は書き換えが必要です。該当するものは、機能が必要かを判断し、
  不要なら無効化の対象に、必要なら Python 3 向けへの移植を別途検討します。
- Subversion を使う場合は、リポジトリの場所、UUID（``svnlook uuid``）、フックが有効かどうか
  （``hooks/`` に拡張子なしの ``post-commit`` などがあるか。``.tmpl`` や ``.bk`` は無効です）、
  cron などの定期ジョブから ``trac-admin`` を呼んでいないかを確認します。
- 認証に htpasswd を使う場合は、どの形式のハッシュが混在しているかを、ハッシュを表示せずに数えます。

  .. code-block:: sh

     awk -F: '{h=$2; if (h ~ /^\$apr1\$/) t="apr1"; else if (h ~ /^\$2[aby]\$/) t="bcrypt"; \
       else if (h ~ /^\{SHA\}/) t="sha1"; else if (length(h)==13) t="des-crypt"; else t="other"; c[t]++} \
       END {for (t in c) print t, c[t]}' /path/to/htpasswd

  ``des-crypt``、``bcrypt``、``sha256/512``\ （``other`` に数えられます）がある場合は、手順 2 で ``passlib`` を導入します。
  ``sha1``\ （``{SHA}``）は、手順 5 で再登録します。
- 正常に開けるチケット、古い Wiki リビジョン、添付ファイル、レポート、リポジトリの代表例を控えます。
  管理者、一般ユーザー、匿名ユーザーそれぞれで見える範囲を移行後に比較します。

2. Python とフォーク版の wheel を用意する
------------------------------------------------------

`インストール手順 <install.html#uv-wheel>`__ では、``trac`` ユーザーのホームに uv を導入します。
このページでは、Subversion のバインディングを同じ Python 向けにビルドするため、
**uv をホスト全体で共有し、Python 本体をホームの外の固定パスに置く** 構成にします。
バインディングのビルドと ``trac`` の仮想環境が、同じ Python を指せるようにするためです。
OS の ``python3`` には依存しないので、OS の Python を更新しても影響しません。

2.1 uv をホスト全体に導入する
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

root で実行します。
``UV_NO_MODIFY_PATH=1`` は、インストーラがシェルの設定ファイルを書き換えないための指定です。

.. code-block:: sh

   curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="/usr/local/bin" UV_NO_MODIFY_PATH=1 sh
   uv --version
   which uv

``which uv`` が ``/usr/local/bin/uv`` を指すことを確認します。uv の更新は root で行います。
一般ユーザーが ``sudo`` で実行する場合は、末尾の ``sh`` を ``sudo -E sh`` にします。
供給元の変更に備える場合は、``https://astral.sh/uv/<バージョン>/install.sh`` のようにバージョンを固定します。

2.2 実行ユーザーと Python の置き場を用意する
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

root で ``trac`` ユーザーと、uv の Python を置く共有ディレクトリを作ります。
Subversion を同じホストの別ユーザー（例 ``svn``）が動かしている場合は、``trac`` をそのグループに加えます。
Trac は Subversion のリポジトリを直接読むためです。

.. code-block:: sh

   getent passwd trac || useradd --create-home --home-dir /home/trac --shell /bin/bash trac
   passwd -l trac
   usermod -aG svn trac
   install -d -o trac -g trac -m 0755 /opt/uv-python

``trac`` ユーザーに切り替え、Python の置き場を環境変数で固定します。
パスワードログインは無効にしてあるので、``sudo -iu trac`` で入ります。

.. code-block:: sh

   sudo -iu trac
   echo 'export UV_PYTHON_INSTALL_DIR=/opt/uv-python' >> ~/.profile
   export UV_PYTHON_INSTALL_DIR=/opt/uv-python

2.3 wheel を取得して仮想環境を作る
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

`GitHub Releases <https://github.com/updateit-co-jp/editroom-tracmoon/releases>`__ のリリースノートを確認し、
対象の wheel を選びます。リポジトリは公開なので、新ホストから直接取得できます。
タグとファイル名は実際の値に置き換えます。root で実行します。

.. code-block:: sh

   install -d -o trac -g trac /home/trac/udi-custom-trac
   cd /home/trac/udi-custom-trac
   TAG=vX.Y.Z.release
   WHEEL=trac-X.Y.Z-py3-none-any.whl
   curl -fLSs -O "https://github.com/updateit-co-jp/editroom-tracmoon/releases/download/${TAG}/${WHEEL}"
   chown trac:trac "$WHEEL"
   ls -l "$WHEEL"

``curl -f`` は HTTP エラーのときにファイルを作らず失敗するので、タグ名やファイル名の誤りはここで分かります。
続けて ``trac`` ユーザーで、Python と仮想環境を作ります。

.. code-block:: sh

   cd ~/udi-custom-trac
   uv python install 3.14
   uv python find 3.14 --managed-python
   uv venv --no-project --python 3.14 --managed-python .venv
   .venv/bin/python -I -c "from compression import zstd; assert zstd.decompress(zstd.compress(b'trac')) == b'trac'"
   uv pip install --python .venv/bin/python /home/trac/udi-custom-trac/"trac-X.Y.Z-py3-none-any.whl[markdown]" Babel passlib
   uv pip check --python .venv/bin/python
   uv run --no-project trac-admin --version
   uv run --no-project tracd --version

- ``uv python find`` が ``/opt/uv-python/`` 配下を指し、OS の Python ではないことを確認します。
  ``uv python install`` のあとに、``~/.local/bin`` が PATH にないという警告が出ても、この構成では使わないので無視できます。
- 表示された Trac のバージョンが選んだ wheel と一致することを確認します。
- ``[markdown]`` は ``markdown-it-py`` を一緒に入れるオプションで、これがあるとチケットの説明・コメントを
  Markdown でも編集できます（本家 Trac 1.6 にはない機能です）。``trac.ini`` の設定は不要で、
  保存形式は従来どおり Trac Wiki なので、移行したチケットはそのまま Markdown に切り替えて編集できます。
  確認は ``uv run --no-project python -c "import markdown_it"`` で行います。
- ``pytz`` は Trac wheel の必須依存として自動的に導入されます。
  ``trac.ini`` の ``default_timezone`` や個人設定の ``Asia/Tokyo`` など、
  地域名のタイムゾーンが移行後も有効であることを確認してください。
- ``passlib`` は、旧 htpasswd に DES crypt、SHA-256、SHA-512、bcrypt が混在する場合に必要です。
  bcrypt を使う場合は、インストール手順と同様に ``bcrypt<4.1.0`` も導入します。
  ``$apr1$`` だけなら不要ですが、入れておいて問題はありません。
- 外部 SMTP サーバーで認証する場合、``use_tls = true`` で通知を送っている場合、大きな添付を許可する場合は、
  `アップグレード手順 <upgrade.html>`__ に記載した TLS とフォーム全体のサイズ制限も確認してください。
- SQLite は Python に同梱されています。PostgreSQL なら ``psycopg2`` または ``psycopg2-binary``、
  MySQL なら ``PyMySQL`` を同じ仮想環境に入れます。

2.4 Subversion の Python バインディングを uv の Python 向けにビルドする
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Subversion のリポジトリを Trac で閲覧する場合だけ必要です。
必要なパッケージは手順 0 で導入済みです。Subversion のソースからバインディングをビルドします。

ビルドは **root 以外の管理者ユーザー** で行い、``make install`` だけ root で行います。
root で ``make check`` を実行すると、権限を無視するために一部のテストが失敗します
（試験では ``locks-test`` の項目が失敗し、root 以外のユーザーでは通りました）。
``trac`` のようなサービス実行ユーザーでのビルドは避けます。ビルドツリーに細工されると、
root の ``make install`` が危険になるためです。

.. code-block:: sh

   # root 以外のユーザーで
   UVPY=/opt/uv-python/cpython-3.14-linux-x86_64-gnu/bin/python3.14
   "$UVPY" --version
   ls "$("$UVPY" -c 'import sysconfig; print(sysconfig.get_paths()["include"])')/Python.h"

   VERSION=1.15.0
   PREFIX="/opt/subversion/${VERSION}-uvpy"
   ls -ld "$PREFIX"          # 存在しないこと
   tar -xzf "subversion-${VERSION}.tar.gz" && cd "subversion-${VERSION}"
   PYTHON="$UVPY" ./configure \
       --prefix="$PREFIX" \
       --sysconfdir=/etc \
       --enable-shared \
       --disable-static \
       --without-apxs \
       --without-berkeley-db \
       --with-lz4=yes \
       --with-utf8proc=yes \
       --with-serf=yes && \
   make -j"$(nproc)" && \
   make swig-py
   make check-swig-py

- ``UVPY`` は ``uv python find 3.14 --managed-python`` が返すパスのうち、パッチ番号を含まないリンクのパスです。
  3.14.x に更新しても、このパスは変わりません。
- ``configure`` の出力に「SWIG python disabled」が出ないことを確認します。
- バインディングは共有ライブラリが必要なので、``--enable-static --disable-shared`` は使えません。
- 既存の Subversion と同じバージョンを再ビルドする場合は、既存のインストール先を上書きせず、
  ``PREFIX`` を別名にします。``PREFIX`` は共有ライブラリの rpath に埋め込まれるため、変えたら ``configure`` からやり直します。

root でインストールし、uv の Python から読み込めることを確認します。

.. code-block:: sh

   # root で（上と同じソースツリーで）
   VERSION=1.15.0
   PREFIX="/opt/subversion/${VERSION}-uvpy"
   test ! -e "$PREFIX" && make install && \
   make install-swig-py swig_pydir="${PREFIX}/lib/svn-python/libsvn" swig_pydir_extra="${PREFIX}/lib/svn-python/svn"

   PYTHONPATH="${PREFIX}/lib/svn-python" /opt/uv-python/cpython-3.14-linux-x86_64-gnu/bin/python3.14 \
       -c 'import svn.core, svn.repos, svn.fs; print(svn.core.SVN_VER_NUMBER)'

バージョン（例 ``b'1.15.0'``）が表示されれば成功です。稼働中の ``svnserve`` が使う ``current`` などのリンクは、
この確認のあとで切り替えます。``trac`` の仮想環境から使えるように、``.pth`` ファイルを置きます。

.. code-block:: sh

   # trac ユーザーで
   cd ~/udi-custom-trac
   SITE=$(uv run --no-project python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
   echo /opt/subversion/current/lib/svn-python > "$SITE/svn.pth"
   uv run --no-project python -c 'import svn.core, svn.repos, svn.fs; print(svn.core.SVN_VER_NUMBER)'

.. note::

   試験では、ビルド・インストール・読み込みまでを確認しました。``make check-swig-py`` の結果は確認していません。
   ``configure`` や ``make swig-py`` が失敗した場合は、エラーの全文を残して原因を調べてください。

プラグインやプロジェクト内の拡張も、更新処理の前に互換性を確認してください。
業務で使うプラグインに移行処理がある場合は、必要なバージョンを入れた状態で ``upgrade`` を実行します。
Apache mod_wsgi を引き続き使う場合は、mod_wsgi 自体が仮想環境と同じ Python でビルドされていることを確認します。
このページの構成では、Apache はリバースプロキシだけを担当し、Trac は uv の Python で動く ``tracd`` が受け持ちます。
OS 配布の mod_wsgi は OS の Python にリンクされるため、uv の Python とは組み合わせられません。

3. 書き込みを止めて移行データを取得する
------------------------------------------------------

最初はリハーサル用のデータを取得します。取得する間、旧サービスの書き込みを止めます。
Web の入口をメンテナンス状態に切り替え、旧 Trac のプロセス、受信メール、リポジトリフック、定期ジョブ、
API 連携など、対象環境に書き込む経路を止めます。
**Trac の DB と Subversion のリポジトリは、同じ時点で取得します。** 片方だけ新しいと、
リポジトリのキャッシュと実際のリビジョンが合わず、変更履歴の表示で同期エラーになります。

旧環境の OS ユーザーで、手順 1 の変数を設定したシェルから次を実行します。
``hotcopy`` の行き先には、元の Trac 環境の外にある、まだ存在しないディレクトリを指定してください。
リンクを経由する場合も、コピー先の実体が元の環境内にないことを確認します。
MySQL/InnoDB ではダンプが ``hotcopy`` のロックを待つことがあるため、下の ``hotcopy`` コマンドの末尾に
``--no-database`` を付けてファイルを取得します。DB は下記の ``mysqldump`` 例で別途取得し、
両方の完了まで全書込みとスキーマ変更を停止します。


.. code-block:: sh

   umask 077
   backup_dir=$(mktemp -d "$HOME/trac-1.6-backup.XXXXXXXX")
   "$old_admin" "$old_env" hotcopy "$backup_dir/project"

複数のプロジェクトがある場合は、環境ごとに ``hotcopy`` を実行します。Subversion のリポジトリも同時に取得します。

.. code-block:: sh

   svnadmin hotcopy /path/to/repos/repo "$backup_dir/repo"
   svnadmin verify "$backup_dir/repo"

- **SQLite** で DB が環境内にある場合、通常はこのコピーに DB ファイルも含まれます。
  ``[trac] database`` に絶対パスを指定した場合や環境外へのシンボリックリンクがある場合は、
  書き込み停止中に実ファイルも別途保存します。
- **添付の保存先がシンボリックリンクの場合**、旧版の ``hotcopy`` が成功しても、コピーに実データが
  含まれるとは限りません。全書込みの停止中に添付の実ディレクトリも保存し、移行先に独立して復元します。
  移行先でリンクの参照先を確認し、本番の実体を共有したまま起動・変換・復旧しないでください。
- **PostgreSQL / MySQL** では Trac のバックアップ結果を確認し、復元に使う DB のダンプを確保します。
  DB 管理者がダンプを別途取得する例は下にあります。クライアントツールと接続設定を用意してください。
- 環境外の htpasswd・htdigest、共有設定、継承したテンプレートやプラグイン、リポジトリとフック、
  Web サーバーや systemd の設定を別途保存します。コピーに含まれるシンボリックリンクの参照先も確認します。
  設定やバックアップには認証情報が含まれるため、転送先でもアクセスを作業者に限定します。
- 仮想マシンのスナップショットなどで作業前の状態にいつでも戻せる場合は、移行先で追加のバックアップを省けます。
  ここで取得するのは、バックアップではなく、旧環境から移行先へデータを移すためのコピーです。

PostgreSQL での取得・復元例です。ホストと DB 名を置き換え、移行先に空の DB を用意します。
復元先で Trac がスキーマの更新に必要な権限を持つよう、復元時のロールと所有者を設定します。

.. code-block:: sh

   pg_dump -h old-db -U trac -Fc -f "$backup_dir/project.pg.dump" trac_old
   pg_restore --exit-on-error --no-owner --no-privileges -h new-db -U trac \
       -d trac_new /path/to/project.pg.dump

MySQL での取得・復元例です。移行先に元の文字セットと照合順序を引き継いだ空の DB を用意します。
各復元コマンドは、ダンプを移行先で読める場所へ移してから実行します。

.. code-block:: sh

   mysqldump -h old-db -u trac -p --single-transaction --skip-lock-tables trac_old > "$backup_dir/project.mysql.sql"
   mysql -h new-db -u trac -p trac_new < /path/to/project.mysql.sql

各コマンドの終了ステータスと出力を確認します。利用中の DB のバージョンに対応した手順は
`PostgreSQL の pg_dump <https://www.postgresql.org/docs/current/app-pgdump.html>`__ または
`MySQL の mysqldump <https://dev.mysql.com/doc/refman/8.4/en/mysqldump.html>`__ を参照してください。
リハーサル用の取得が完了したら旧サービスを再開できます。本番切替では、当日のデータ取得から切替判定まで書き込みを停止します。

4. 別の環境に復元して Trac のデータを更新する
------------------------------------------------------

新ホストでは、取得したデータを ``trac`` ユーザーが読み取れる場所に転送します。
リハーサル用のコピーを、本番とは別のディレクトリに作ります。ここでは、環境の親ディレクトリ
``/var/trac-rehearsal/projects`` の下に、プロジェクトを並べる例にします。
複数プロジェクトを、``tracd`` の ``-e`` で一括して公開できます。

.. code-block:: sh

   # root で
   REH=/var/trac-rehearsal
   test ! -e "$REH" && echo "OK: 未作成" || echo "既に存在: 中止"
   install -d -m 0755 "$REH/projects"
   cp -a /path/to/transferred-backup/projects/. "$REH/projects/"
   cp -a /path/to/transferred-backup/htpasswd "$REH/.htpasswd"
   chown -R trac:trac "$REH"
   chmod 640 "$REH/.htpasswd"

新しい ``trac`` ユーザーが環境の設定、DB、添付ファイル、ログの読み書きに必要な権限を持つことを確認します。
OS ユーザーが異なる場合は、OS 管理者が新環境側の所有者とグループを調整します。
``conf/trac.ini`` と継承先の設定、シンボリックリンクを見直し、次を済ませてから新しい ``trac-admin`` を実行してください。

- SQLite ではコピー側のファイルを参照します。環境外から持ち込んだ SQLite ファイルは、
  例えば新環境の ``db/trac.db`` に置いて ``database = sqlite:db/trac.db`` にします。
- PostgreSQL / MySQL では復元済みの新しい DB を接続先に設定します。リハーサルと本番用でも DB を分けます。
  新環境の DB ユーザーの権限や接続制御も変更し、旧本番 DB に接続できないようにします。
- ``[inherit]``、添付ファイルの保管場所、認証ファイル、リポジトリ、ログや静的ファイルの絶対パスを新環境に合わせます。
  リポジトリは別途復元し、フックと CI 連携の向き先を確認します。
  Subversion では、リポジトリのパスと UUID が旧環境と同じであれば、Trac が DB に持つキャッシュをそのまま使えます。
- **フォーク版で動かないプラグインを無効化します。** 各環境の ``plugins/`` にあるファイルを別の場所へ移し、
  ``conf/trac.ini`` の ``[components]`` から、そのプラグインを有効にしている行
  （``プラグイン名.* = enabled``）を削除します。移さずに放置すると、起動時にエラーになる場合があります。

  .. code-block:: sh

     # root で。<project> は環境名
     E="$REH/projects/<project>"
     sudo -u trac install -d "$E/plugins.disabled"
     sudo -u trac sh -c "mv $E/plugins/* $E/plugins.disabled/ 2>/dev/null; true"
     grep -n "<プラグイン名>" "$E/conf/trac.ini"

- リハーサルでは外部からのアクセスを制限し、SMTP や通知プラグインの送信先を検証用にします。
  連携ジョブやフックは本番システムに書き込まない状態で実施します。

更新するのは復元した環境です。``upgrade`` が失敗したら原因とログを確認し、修正した上で未更新のコピーからやり直します。
新しい ``trac-admin`` が既存のスキーマを判定します。``Database is up to date`` と表示された場合は、その DB の更新は不要です。
**複数のプロジェクトは、環境ごとに実行します。** スキーマのバージョンが環境ごとに違うことがあるためです。

.. code-block:: sh

   # trac ユーザーで
   cd ~/udi-custom-trac
   REH=/var/trac-rehearsal
   (
     set -e
     for p in project1 project2; do  # 実際のプロジェクト名に置き換える
       echo "=== $p"
       uv run --no-project trac-admin "$REH/projects/$p" upgrade
       uv run --no-project trac-admin "$REH/projects/$p" wiki upgrade
       uv run --no-project trac-admin "$REH/projects/$p" permission list
       uv run --no-project trac-admin "$REH/projects/$p" repository list
     done
   )

- ``upgrade`` は既定で、更新前の DB を ``db/`` にバックアップします。仮想マシンのスナップショットなどで戻せる場合は、
  ``upgrade --no-backup`` でバックアップを省けます。
- ``wiki upgrade`` で、同梱 Wiki のヘルプを更新します。Markdown の書き方を説明する
  ``MarkdownFormatting`` と ``MarkdownFormatting/ja`` の両方に本文があることを検査します。
  更新後に同梱ページが欠落または空になる場合は、Wiki ページを保存する前に中止します。
  上の手順では失敗した時点でループを止めます。先に実行した ``upgrade`` は取り消されません。
  対象プロジェクトと使用中の配布物を確認してください。
  旧開発版で移行済みの場合も、DB の更新だけでは Wiki ページは追加されません。
  バックアップを取り、新版で対象プロジェクトの ``wiki upgrade`` を実行してください。
  これは同梱 Wiki 全体の更新です。上記 2 ページは最終更新者が ``trac`` 以外なら保持します。
  本文が空の独自ページには警告を出し、他のページの更新は続けます。警告に表示されたページを確認し、
  必要に応じて内容を編集してください。
  ``wiki import`` などで更新者が ``trac`` になっている独自の内容は事前に退避してください。
  ``wiki upgrade`` で追加される同梱ヘルプは、新規環境と同じく読み取り専用です。
  既存ページの読み取り専用設定は変わりません。以前の移行で追加したページや
  下記の ``wiki load`` で個別に追加したページは、必要に応じて Wiki 管理者が
  読み取り専用に変更してください。
- ``repository list`` で、リポジトリのパスが新環境に合っていることを確認します。
  Subversion では、``svnlook youngest /path/to/repos/repo`` の値と、Trac の DB が記録している最新リビジョンが
  一致することも確認します。DB のほうが新しいと、手順 3 の取得時点がずれています。
- Web サーバーが ``/chrome/`` の静的ファイルを直接配信していた場合（旧環境の ``Alias``）は、
  フォーク版ではその設定を外します。``tracd`` が配信します。直接配信したい場合は
  ``uv run --no-project trac-admin "$REH/projects/<project>" deploy /path/to/new-deploy`` で生成し、配信先を切り替えます。
- リポジトリのキャッシュ再同期が必要な場合は、パスと読み取り権限を確認してから
  ``uv run --no-project trac-admin "$REH/projects/<project>" repository resync <リポジトリ名>`` を実行します。
  リビジョン数が多いと時間がかかります。

移行先プロジェクトの添付保存
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

設定対象は各プロジェクトの ``conf/trac.ini`` の既存の ``[attachment]`` セクションです。
trac moon 1.8.0 以降で使用できます。この例は既定値です。
変換・逆変換・復旧の管理コマンドも、必ず Trac サービスと同じ OS ユーザーで実行します。
保存用ディレクトリはそのユーザーのみがアクセスできるように作成されます。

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
PNG・JPEG・GIF は、画面のスクリーンショットなどで容量が減ることがあるため、既定では除外しません。
設定を保存してサービスを再起動しても、過去の添付を自動で変換したり、設定したレベルで圧縮し直したりはしません。

本家 Trac 1.6.x のファイルを直接圧縮してはいけません。Python 3.14 以上で上記の zstd 検査に
成功した環境を使い、手順 4 で復元・upgrade したコピー先だけを対象にします。
複数環境がある場合は、それぞれの ``conf/trac.ini`` と DB 接続先を確認してください。
まず書込みが止まったリハーサル用の 1 環境を選びます。

.. code-block:: sh

   admin=/home/trac/udi-custom-trac/.venv/bin/trac-admin
   env=/var/trac-rehearsal/projects/project1
   "$admin" "$env" attachment compress --dry-run

`添付の設定と既存添付の移行 <upgrade.html#attachment-migration>`__ に従い、同時点の DB と files の
バックアップ、復元試験、必要容量とスキップ理由を確認してから ``--apply`` に進みます。
中断・エラー時は原本と復旧情報を保持し、`添付変換の中断・復旧 <upgrade.html#attachment-recovery>`__ に従って確認します。
通常サービスは停止済みか自動検知しないため、変換・復旧中の全書込みの停止は管理者が確認します。
復旧できない記録・未参照ファイルは推測で削除せず、内容ハッシュ・サイズ・件数が確認できるまで書込みを再開しません。
本番コピーは手順 6 で取り直すため、移行する場合はその時点のコピーについても同じ確認を行います。
切戻し時は手順 7 のとおり、移行元の旧 DB と files を組で使用します。

旧開発版で移行済みの環境で Markdown ヘルプだけを補う場合
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

同梱 Wiki 全体を更新せず、欠けているページだけを追加することもできます。
サービスの書き込みを止め、バックアップを取ってから、手順 2.3 で新版の wheel を導入した
同じ仮想環境の ``trac-admin`` と Python を使います。

.. code-block:: sh

   cd ~/udi-custom-trac
   TRAC_ENV=/path/to/migrated-project  # 実際の移行先に置き換える
   ./.venv/bin/trac-admin "$TRAC_ENV" wiki list
   PAGES=$(./.venv/bin/python -I -c 'import trac.wiki; from pathlib import Path; print(Path(trac.wiki.__file__).parent / "default-pages")')

一覧にないページの行だけを実行します。**既存ページに実行すると内容が更新されます。**
ファイル名の ``%2F`` はページ名の ``/`` に対応します。

.. code-block:: sh

   ./.venv/bin/trac-admin "$TRAC_ENV" wiki load "$PAGES/MarkdownFormatting"
   ./.venv/bin/trac-admin "$TRAC_ENV" wiki load "$PAGES/MarkdownFormatting%2Fja"

手順 5.4 でリンクと本文を確認してください。

古い環境のデフォルトレポートの修正
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

古い環境の ``upgrade`` で、次のような表示が出ることがあります。

.. code-block:: text

   レポート 1, 2, 3, 4, 5, 7, 8 をアップグレードできなかったため
   "ambiguous column name" エラーが起きないように手動で変更する必要が
   あるかも知れません。

チケットの列挙値に ``description`` 列が加わったため、デフォルトレポートの ``description`` が曖昧になるものです。
自動修正は、レポートを改変していない場合だけ効きます。日本語化などで列名を書き換えていると、手動で直す必要があります
（`UPGRADE.rst <https://github.com/updateit-co-jp/editroom-tracmoon/blob/main/UPGRADE.rst>`__ の
「Description field added to ticket enums」）。

まず、対象のレポートで ``description`` の出現数と、``ticket`` のエイリアスを確認します（読み取りだけです）。

.. code-block:: sh

   # trac ユーザーで
   cd ~/udi-custom-trac
   uv run --no-project python - <<'PY'
   import sqlite3,re
   db="/var/trac-rehearsal/projects/<project>/db/trac.db"
   c=sqlite3.connect("file:"+db+"?mode=ro",uri=True)
   for rid,q in c.execute("select id,query from report where id in (1,2,3,4,5,7,8) order by id"):
       occ=len(re.findall(r"(?<![\w.])description\b",q))
       alias=re.findall(r"\bFROM\s+ticket(?:\s+AS)?\s+(\w+)",q,re.I)
       print(rid,"description:",occ,"alias:",alias)
   PY

どのレポートも ``description`` が 1 か所で、``ticket`` のエイリアスが ``t`` であれば、
Trac を停止した状態で、次のように ``t.description`` に置き換えます。
``assert`` で、1 か所でないレポートがあれば何も更新せずに止まります。

.. code-block:: sh

   uv run --no-project python - <<'PY'
   import sqlite3,re
   db="/var/trac-rehearsal/projects/<project>/db/trac.db"
   c=sqlite3.connect(db)
   n=0
   for rid,q in c.execute("select id,query from report where id in (1,2,3,4,5,7,8)").fetchall():
       new,cnt=re.subn(r"(?<![\w.])description\b","t.description",q)
       assert cnt==1,(rid,cnt)
       c.execute("update report set query=? where id=?",(new,rid))
       n+=1
   c.commit()
   print("updated",n)
   PY

置き換えたあとは、リハーサルで対象のレポートを実際に開いて、エラーが出ないことを確認します。
利用者が作成したレポートも、``description`` を含み ``enum`` と結合しているものは、同様の修正が必要になることがあります。

.. note::

   試験では、``upgrade`` の出力で、この表示が出ることを確認しました。上の置き換えの結果までは確認していません。

5. リハーサルで動作を照合する
------------------------------------------------------

5.1 tracd を systemd で常駐させる
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

`インストール手順 <install.html#systemd-daemon-trac>`__ のユニットを、複数プロジェクト向けに調整します。
旧環境が ``/trac`` などの接頭辞を使っていた場合は、``tracd --base-path`` で同じ接頭辞を指定します。
``-e`` は環境の親ディレクトリで、``--basic-auth`` の先頭の ``*`` はすべてのプロジェクトに同じ認証ファイルを使う指定です。
``tracd`` は ``/<プロジェクト名>/login`` へのアクセスのときだけ認証します。匿名での閲覧は、従来どおり認証なしで使えます。

.. code-block:: sh

   # root で
   tee /etc/systemd/system/trac.service >/dev/null <<'UNIT'
   [Unit]
   Description=trac moon
   After=network.target

   [Service]
   User=trac
   Group=trac
   SupplementaryGroups=svn
   WorkingDirectory=/home/trac/udi-custom-trac
   Environment=UV_PYTHON_INSTALL_DIR=/opt/uv-python
   ExecStart=/usr/local/bin/uv run --no-project --no-python-downloads tracd --hostname 127.0.0.1 --port 8000 --base-path /trac -e /var/trac/projects --basic-auth "*,/var/trac/.htpasswd,Trac"
   Restart=on-failure

   [Install]
   WantedBy=multi-user.target
   UNIT
   systemd-analyze verify /etc/systemd/system/trac.service
   systemctl daemon-reload

- ``SupplementaryGroups=svn`` は、Subversion のリポジトリを読むためのグループです。環境に合わせてください。
- **レルム**\ （``--basic-auth`` の最後の値）は、旧環境の ``AuthName`` と\ **同じ値**\ にします。
- ``--no-python-downloads`` で、起動時にインターネットへ取りに行かず、``UV_PYTHON_INSTALL_DIR`` の Python を使います。
- 上の例は本番のパスです。**リハーサル中は、ユニット本体を変えずに、drop-in（上書き設定）でリハーサル用のデータを指します。**
  本番に切り替えるときは、drop-in を削除するだけで本番のパスに戻ります。

  .. code-block:: sh

     mkdir -p /etc/systemd/system/trac.service.d
     tee /etc/systemd/system/trac.service.d/rehearsal.conf >/dev/null <<'UNIT'
     [Service]
     ExecStart=
     ExecStart=/usr/local/bin/uv run --no-project --no-python-downloads tracd --hostname 127.0.0.1 --port 8000 --base-path /trac -e /var/trac-rehearsal/projects --basic-auth "*,/var/trac-rehearsal/.htpasswd,Trac"
     UNIT
     systemctl daemon-reload
     systemctl enable --now trac.service
     systemctl is-active trac.service
     ss -ltnp '( sport = :8000 )'

  空の ``ExecStart=`` は、元のコマンドを取り消して次の行で置き換えるための記述です。
  切り戻しは ``rm /etc/systemd/system/trac.service.d/rehearsal.conf && rmdir /etc/systemd/system/trac.service.d &&
  systemctl daemon-reload && systemctl restart trac.service`` です。

5.2 Apache をリバースプロキシにする
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

`HTTPS 公開ガイド <https.html>`__ の構成を選びます。まず、HTTP でプロキシだけを確認する例です。
Apache は入口だけを担当します。

.. code-block:: sh

   # root で
   a2enmod proxy proxy_http
   tee /etc/apache2/conf-available/trac.conf >/dev/null <<'CONF'
   ProxyRequests Off
   ProxyPreserveHost On
   RedirectMatch ^/trac$ /trac/
   ProxyPass        /trac/ http://127.0.0.1:8000/trac/
   ProxyPassReverse /trac/ http://127.0.0.1:8000/trac/
   CONF
   a2enconf trac
   apache2ctl configtest
   systemctl reload apache2

.. code-block:: sh

   curl -sI http://127.0.0.1:8000/trac/<project>/ | head -3
   curl -sI http://127.0.0.1/trac | head -3
   curl -sI http://127.0.0.1/trac/<project>/ | head -3
   systemctl is-enabled trac.service apache2.service

``/trac`` が ``/trac/`` にリダイレクトされ、プロジェクトのトップが 200 で返ることを確認します。
旧環境の Apache にあった ``Alias /trac/chrome/...`` や、``mod_wsgi`` の設定（``WSGIScriptAlias``）、
``/login`` への ``LocationMatch`` による認証は、この構成では不要です。移行先には持ち込みません。
HTTPS で公開する場合は、`HTTPS 公開ガイド <https.html>`__ の仮想ホストに置き換え、``trac.ini`` の
``[trac]`` に ``base_url``、``use_base_url_for_redirect``、``secure_cookies`` を設定します（本書の試験は HTTP でした）。

5.3 認証を確認する
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

旧サイトが Apache の外部認証を使う場合は、そのログイン名が新環境でも同じになるよう、検証時に認証を組み込んでください。

パスワードを引き継ぐ場合
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

``tracd --basic-auth`` では移行先にコピーした htpasswd を指定します。``$apr1$`` は引き続き検証できます。
認証を Apache から ``tracd`` に移すため、\ **DES crypt、SHA-256、SHA-512 の形式**\ は ``passlib`` で検証します。
手順 2.3 で ``passlib`` を導入してあることを確認し、これらの形式のユーザー全員でログインを試してください
（試験では、``passlib`` を導入した状態で ``tracd`` が起動しログインできることまでを確認し、
DES crypt 形式のユーザーのログインは確認していません）。
ログインできない場合は、そのユーザーのパスワードを bcrypt で再登録します。
``{SHA}`` （ソルトなし SHA-1）のユーザーは、必ず bcrypt でパスワードを再登録してください。
ファイルに既存形式と bcrypt を混在させられます。新規作成やパスワード変更には Apache の
``htpasswd -B -C 10 /path/to/htpasswd username`` を使うと、bcrypt の ``$2y$`` 形式で保存されます。
bcrypt のパスワードは UTF-8 で 72 バイト以内に収めてください。
Apache が認証を担当し続ける構成にする場合は、移行先の ``AuthUserFile`` にコピーしたファイルを指定し、Apache 側でログインを確認します。
Digest 認証を引き継ぐ場合は ``tracd --auth`` に ``プロジェクト名,htdigest のパス,旧レルム`` を指定します。

パスワードを引き継がずにユーザーを再登録する場合
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

移行先では新しい認証ファイルを使い、継続利用するユーザーに以前と異なるパスワードを設定します。
旧認証ファイルは切り戻し用に保管します。LDAP や SSO などが認証を担当する場合は、認証基盤側で移行先へのアクセスを許可するユーザーを選びます。
古いパスワードや認証基盤のセッションも失効させる場合は、認証基盤側で対応します。

Basic 認証に使う htpasswd を新規作成する例です。``admin`` と ``user1`` は実際のログイン名に置き換えてください。
``-c`` は初回だけ指定します。実行前に、作成先の ``htpasswd-new`` が存在しないことを確認します。

.. code-block:: sh

   cd ~/udi-custom-trac
   (umask 077; htpasswd -cB -C 10 "$PWD/htpasswd-new" admin)
   htpasswd -B -C 10 "$PWD/htpasswd-new" user1

認証を担当するサービス（``tracd --basic-auth`` または Apache の ``AuthUserFile``）に新しいファイルを指定し、
サービスの実行ユーザーが読み取れるようファイルの所有者と権限を調整します。
移行先のアクセスを作業者に限定し、Trac を停止した状態で、復元済みの **移行先 DB** に対して次の SQL を実行します。
利用中の DB のクライアントで接続先を確認し、削除をコミットしてから Trac を起動します。
DB が SQLite の場合は、手順 4 で確認した移行先の DB ファイルを開きます。
複数のプロジェクトがある場合は、環境ごとに実行します。
この操作で引き継いだ Trac のログインセッションがすべて無効になり、利用者は再ログインが必要になります。

.. code-block:: sql

   DELETE FROM auth_cookie;

移行したチケットやコメントには従来のユーザー名が残ります。同じユーザー名で再登録すると、移行済みの権限とグループ所属が適用されます。
公開前に ``trac-admin`` の ``permission list`` で直接付与した権限とグループ所属を見直してください。
新しい管理者名を使う場合は、移行先で ``permission add <ログイン名> TRAC_ADMIN`` を実行します。
新しいパスワードで管理者がログインできることと、再登録しなかったユーザーの旧パスワードや旧ログイン Cookie で認証できないことを確認します。

5.4 移行後の確認
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

- ログイン・ログアウト、管理画面の操作、一般ユーザーと匿名ユーザーの閲覧・書き込み権限を移行後の運用方針と照合します。
  匿名で閲覧できることと、ログインするときだけ認証が走ることも確認します。
- チケット番号、コメント・変更履歴、カスタムフィールド、ワークフロー、レポートを確認します。
  手順 4 で修正したレポートは、実際に開いてエラーが出ないことを確認します。
- 日本語の文字化けがないことを確認します（文字コード設定は ``[trac] default_charset`` など旧環境から引き継ぎます）。
- Wiki の履歴と添付ファイル、チケットの旧添付を開き、テスト用のチケット・Wiki・添付の作成や更新も試します。
- チケットのコメント欄に「書式のヘルプ」として ``WikiFormatting`` と ``MarkdownFormatting`` が並び、
  後者から Markdown の説明が開くことを確認します。リンクは選択中の書式ではなく、存在するページに応じて表示されます。
  ページがあるのに表示されない場合は、Web 側が更新先と同じバージョン、同じプロジェクトを参照しているか確認します。
- Git・Subversion の参照（``/browser``、``/log``）、変更セットへのリンク、通知、プラグイン、外部連携を確認します。
- Trac と Web サーバーのログ（``journalctl -u trac.service``、Apache のエラーログ）にエラーがないことを確認し、
  旧構成への切り戻しを試します。

6. 本番を切り替える
------------------------------------------------------

1. 停止時間を案内し、旧サービスと連携ジョブを止めます（Web の入口、``svnserve`` など）。
   手順 3 のデータ取得を、この時点でやり直します。Trac の DB とリポジトリは、同時に取得します。
2. 手順 4 を当日のコピーと新しい空の DB に対して実行します。リハーサル中に作ったチケットなどが本番へ入らないよう、
   本番用の環境とリハーサル用の環境を別にします。リハーサルのデータは引き継ぎません。
   ユーザーを再登録する方式では、手順 5 の認証先設定とログインセッションの無効化を本番用のコピーにも適用します。
3. ``tracd`` を本番のパスで起動します。手順 5.1 の drop-in を削除して ``daemon-reload`` し、``trac.service`` を再起動します。
4. プロキシの転送先や DNS を切り替えます。ホスト名やパスを変える場合はリダイレクトを設定し、既存リンクが開くことを確認します。
   切替中は旧環境と新環境の両方に利用者が書き込める状態を避けます。
5. 作業者だけで HTTPS、ログイン、閲覧、書き込み、添付とログを確認します。確認後に利用者のアクセスと本番連携を再開します。
6. 旧サービス、旧プロジェクト、旧 DB、停止直後のデータ取得は、切り戻しに備えて保持します。

7. 問題があれば切り戻す
------------------------------------------------------

新サービスと連携ジョブを止め、公開 URL の向き先を旧サービスに戻します。
旧バージョンは旧プロジェクトと旧 DB の組み合わせで起動します。旧データを変更していた場合は、
切替直前のプロジェクトと DB を組にして復元します。
旧環境でログイン、チケット表示、添付ダウンロード、書き込みを確認し、連携ジョブを再開します。

切替後に新環境で利用者の更新があった場合は、新環境のプロジェクトと DB も保全します。
更新差分を確認し、旧環境に反映する方法を決めてから利用者の書き込みを再開してください。

移行後のフォーク版の更新は `アップグレード手順 <upgrade.html>`__ を参照してください。
