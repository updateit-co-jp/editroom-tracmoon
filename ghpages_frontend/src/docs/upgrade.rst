アップグレード手順
============================

uv で運用している Trac を配布 wheel で更新する手順です。
本家 Trac 1.6.x から移行する場合は `本家の Trac 1.6.x から引っ越してくる <migration-1.6.html>`__ を参照してください。
以下では `インストール手順 <install.html>`__ の構成を例にします。別の構成では
サービス名、仮想環境、プロジェクト、wheel のパスを実際のものに置き換えます。

更新前に確認する
--------------------------------

- `GitHub Releases <https://github.com/updateit-co-jp/editroom-tracmoon/releases>`__ から
  更新先の wheel とリリースノートを取得します。戻すときに備えて旧 wheel と依存パッケージも確保します。
- `UPGRADE.rst（英語の原文） <https://github.com/updateit-co-jp/editroom-tracmoon/blob/main/UPGRADE.rst>`__ の
  ``pip`` の手順は、このフォークの運用対象外です。この手順書の ``uv pip`` と ``uv run --no-project`` を使ってください。
- 添付圧縮を含む版には標準の ``compression.zstd`` が利用できる Python 3.14 以上が必要です。Python 3.13 の仮想環境は引き継げません。この手順では uv 管理の Python 3.14 を使います。
  更新時に Python も切り替える場合は、事前に別の作業ディレクトリに Python 3.14 の仮想環境を
  用意し、新しい wheel と必要な依存パッケージを入れてください。
- プラグイン、データベースドライバー、Subversion の Python バインディングを使っている場合は、
  更新先の Trac と Python で動作する組み合わせを確認します。
  本番のバックアップを復元した検証環境で、更新と復旧を試してから作業します。

- 外部 SMTP サーバーで認証する場合は ``[notification] use_tls = true`` が必要です。
  SMTP サーバーが STARTTLS に対応していることを確認してください。
- ``use_tls = true`` の場合は、認証の有無にかかわらず SMTP サーバーの証明書とホスト名を検証します。
  本家 Trac 1.6 は検証しないため、これまで届いていた通知も、自己署名や社内 CA の証明書が信頼されていない場合や、
  ``smtp_server`` が IP アドレスなど証明書と異なる名前の場合は送信に失敗します。
  証明書または CA を Python が使う信頼ストアに追加し（Trac のプロセスに環境変数 ``SSL_CERT_FILE`` を設定する方法もあります）、
  ``smtp_server`` には証明書に記載された名前を設定してください。移行試験で通知メールの送信も確認します。
- Trac 自身の Basic 認証では、ソルトなし SHA-1 の htpasswd ``{SHA}`` 形式でのログインはできません。
  対象ユーザーのパスワードを bcrypt で再登録し、passlib と ``bcrypt<4.1.0`` を導入してください。
  Web サーバー側に認証を委ねる場合には Trac 自身の検証処理は使われません。
- ``[trac] max_urlencoded_body_size`` は URL エンコード形式の本文全体に適用します（既定 8388608 バイト、8 MiB）。
  multipart では、パーサーがメモリから一時ファイルに退避したテキスト項目の合計バイト数に同じ上限を適用します。
  メモリに収まったテキスト項目と添付ファイルは、この合計に含みません。
  ``[trac] max_multipart_body_size`` は、すべての項目と添付ファイル、区切りなどを含む multipart 本文全体の上限です
  （既定 134217728 バイト、128 MiB）。いずれの設定も、上限を超えると HTTP 413 を返します。
  大きな添付を許可する場合は、ファイル単位の ``[attachment] max_size`` とリバースプロキシの制限も確認してください。

サービスを停止してバックアップする
------------------------------------------------------------------

OS 管理者がサービスを停止し、利用者からの書き込みを止めます。

.. code-block::

   sudo systemctl stop trac.service

``trac`` ユーザーで、更新前の仮想環境を使ってバックアップします。
``hotcopy`` の出力先には、まだ存在しないディレクトリを指定してください。

以下は SQLite など、DB 込みの ``hotcopy`` を利用する例です。**MySQL/InnoDB の場合**、
通常の ``hotcopy`` は自分自身が保持するロックをダンプが待つことがあります。
下の ``hotcopy`` 行は末尾に ``--no-database`` を付けてファイルだけを取得し、
全書込みとスキーマ変更を止めたまま、別途 ``mysqldump --single-transaction --skip-lock-tables``
で DB を保存してください。ファイルだけのコピーや中断したダンプでは移行できません。
`1.6 移行手順の取得・復元例 <migration-1.6.html>`__ に従い、両方を別環境に復元して添付を確認します。

.. code-block::

   cd ~/udi-custom-trac
   mkdir -p "$PWD/backups"
   backup_id=$(date +%Y%m%d-%H%M%S)
   uv run --no-project trac-admin "$PWD/project" hotcopy "$PWD/backups/project-$backup_id"
   uv pip freeze --python .venv/bin/python > "$PWD/backups/python-$backup_id.txt"

既存環境が uv 以外で作られている場合も、バックアップには現在使っている環境の
``trac-admin`` を使用します。認証ファイルやプロジェクト外の設定・データも別途保存し、
PostgreSQL や MySQL を使っている場合はデータベースの復元手順も確認します。
バックアップが完了したことを確認してから更新に進みます。

新しい wheel とプロジェクトを更新する
----------------------------------------------------------------------

同じ Python を使う場合は、``trac`` ユーザーで、サービスが使う ``.venv`` に
更新先の wheel をインストールします。

.. code-block::

   uv pip install --python .venv/bin/python --upgrade "/path/to/trac-X.Y.Z-py3-none-any.whl[markdown]"

``[markdown]`` は、チケットの Markdown 編集に必要な ``markdown-it-py`` を一緒に入れるオプションです。
以前の wheel を ``[markdown]`` なしで入れていた環境でも、これを付けて更新すると Markdown モードが有効になります。
Markdown 自体は ``trac.ini`` の変更を必要としません。添付の新規保存は既定で圧縮が有効になるため、下の添付設定も確認します。
地域名のタイムゾーンに必要な pytz は Trac wheel の必須依存となりました。
旧版で pytz が未導入の場合でも、上記の更新コマンドで自動的に導入されます。

Python も切り替える場合は、上で用意した新しい作業ディレクトリで以降のコマンドを実行し、
``trac.service`` の ``WorkingDirectory`` をそのディレクトリに更新します。
プロジェクトや認証ファイルには実際に保存されている絶対パスを指定します。
ユニットを編集した場合は、サービスの起動前に OS 管理者が ``sudo systemctl daemon-reload``
を実行します。

仮想環境の依存関係と Trac のバージョンを確認します。

.. code-block::

   .venv/bin/python -I -c "from compression import zstd; assert zstd.decompress(zstd.compress(b'trac')) == b'trac'"
   uv pip check --python .venv/bin/python
   uv run --no-project tracd --version
   uv run --no-project python -c "from trac.util.datefmt import get_timezone; assert get_timezone('Asia/Tokyo') is not None"

地域名のタイムゾーンを使用している場合は、更新後の検証環境で設定と日時の表示・保存も確認してください。

表示されたバージョンが更新先と一致したら、プロジェクトを更新します。
以下は元の作業ディレクトリで実行する場合の例です。

.. code-block::

   uv run --no-project trac-admin "$PWD/project" upgrade

同梱 Wiki ドキュメントを更新する場合は、続けて
``uv run --no-project trac-admin "$PWD/project" wiki upgrade`` を実行します。
Markdown の書き方を説明する ``MarkdownFormatting`` ページは、このコマンドで既存のプロジェクトに追加されます。
``upgrade`` が失敗した場合は、サービスを停止したままエラーを確認します。

MySQL で v46 から v47 への更新を中断した場合は、書込みを止めたまま同じ新版で
``upgrade`` を再実行してください。MySQL では添付管理表と索引の作成が別々に
確定します。管理表が空で、定義が作成途中または作成完了時のものと一致するときだけ再開します。
再開時には検証用の一時表を作る権限も必要です。行や定義が想定外の場合は表やバージョンを
手動で書き換えず、原因を確認し、必要なら更新前に取得した DB と files を一組で復元します。

.. _attachment-migration:

添付の設定と既存添付の移行
---------------------------------------

設定対象は各プロジェクトの ``conf/trac.ini`` の既存の ``[attachment]`` セクションです。
この例は既定値です。リリースノートで添付圧縮の対応版か確認してから使用してください。
変換・逆変換・復旧の管理コマンドも、必ず Trac サービスと同じ OS ユーザーで実行します。
保存用ディレクトリはそのユーザーのみがアクセスできるように作成されます。

.. code-block:: ini

   [attachment]
   compression_enabled = true
   compression_level = 1
   compression_ignore_extensions = .zst,.zstd,.zip,.gz,.gzip,.tgz,.bz2,.tbz,.tbz2,.xz,.txz,.tzst,.7z,.rar,.lz4,.lzma,.br,.z,.svgz,.jar,.war,.apk,.epub,.docx,.docm,.xlsx,.xlsm,.pptx,.pptm,.odt,.ods,.odp,.jpg,.jpeg,.png,.gif,.webp,.avif,.heic,.heif,.mp3,.aac,.m4a,.ogg,.opus,.flac,.mp4,.m4v,.mov,.webm,.mkv

未設定でも有効です。新規添付・同名置換を未圧縮にするには ``compression_enabled = false`` とします。
無効にしても圧縮済みの添付は読めます。レベルは圧縮率の百分率ではなく整数です。
独自プラグイン等が ``Attachment.path`` を直接開く、物理ファイルサイズを取得する、
またはそのパスを外部Webサーバーへ渡す場合は注意が必要です。圧縮済み添付の ``Attachment.path`` は
内部の圧縮済み実体を指します。元内容には ``Attachment.open()``、元サイズには ``Attachment.size`` を使い、
導入前に適合性を確認してください。対応までは新規圧縮を無効化できます（圧縮済みの添付は設定だけでは旧形式に戻りません）。
``1`` ～ ``22`` のうち、実行環境の zstd がサポートする整数を指定します。
通常は ``1`` を使い、高くする前に保存時間とメモリを測定してください。
除外リストを指定すると既定リストを置き換えます。カンマ区切り・大文字小文字を区別しない末尾一致で、
例として ``.gz`` は ``archive.tar.GZ`` にも一致します。明示的な空値は「拡張子による除外なし」です。
除外対象は元の内容を保存し、除外外でも容量が減らない添付は未圧縮のままです。
添付ディレクトリ内の ``ticket`` や ``wiki`` などがシンボリックリンクの場合、その配下の新規添付は未圧縮で保存し、
既存添付の変換はエラーとして報告します。
設定変更だけでは過去の添付を変換したり圧縮し直したりしません。
添付本体はファイルとして保存し、SQLite などの DB には管理情報だけを保存します。
圧縮済み添付のダウンロードでは X-Sendfile を使わず、内容を検証して、展開済みの一時ファイルから返します。
添付の保存先には、同時に読み出す添付の展開後サイズに応じた作業用の空き容量が必要です。
Linux では切替前に所有者・グループ・モードに加え、サービスから参照できる POSIX ACL と
拡張属性も照合します。ACL と user 名前空間の属性は複製し、その他の属性が一致しなければ
推測で複製せず切替を中止します。特権でのみ参照できる属性や、macOS・Windows の
ネイティブ ACL の保持はこの検査では保証しません。これらに依存する環境では圧縮を無効にし、
実際のファイルシステム上のコピーで圧縮・逆変換後の権限を確認するまで移行しないでください。

既存添付をそのまま使う場合、下記の変換は不要です。添付の登録内容は従来どおりで、保存済みの
ファイルだけを圧縮してサーバーの使用量を減らしたい場合に、管理者が明示的に変換します。

1. 対象環境と同じ版の Python・Trac を使用します。本番と切り離したコピーへ DB と files の同じ時点のバックアップを
   復元し、読み出せることを確認します。まずそのコピーを対象に手順を試してください。既存本番の
   Web／WSGI、連携ジョブ、添付を変更する全 CLI は変換中に停止します。
   管理コマンドは並行する変換コマンドを排他しますが、通常サービスが停止済みかまでは検知しません。
   全書込み経路の停止は管理者が確認する必要があります。
2. 対象を一つに絞って、書込みを停止したまま新版の管理コマンドを使います。以下のパスは実際の対象に置き換えてください。

   .. code-block:: sh

      admin=/home/trac/udi-custom-trac/.venv/bin/trac-admin
      env=/absolute/path/to/project
      "$admin" "$env" help attachment compress
      "$admin" "$env" attachment compress --dry-run

   コマンドが見つからない版で続行しないでください。対象件数・論理サイズ・現在の保存サイズ、
   スキップ理由、作業用領域の見積もり、実行時の圧縮設定を確認します。dry-run では保存先に書き込まず圧縮出力のサイズを数えて
   添付本体の削減見込み（``estimated_payload_savings``）を求めますが、実際のファイルシステム割当量・DB 増減は計測しません。
   適用後の ``measured_payload_savings`` は添付本体の実測バイト数差であり、DB・管理情報やファイルシステム
   全体の容量差ではありません。復旧用の原本、一時ファイル、バックアップの容量も確保してください。
3. 結果とバックアップを確認してから、同じ対象・設定で変換します。

   .. code-block:: sh

      "$admin" "$env" attachment compress --apply
      "$admin" "$env" attachment compress --dry-run

   少量ずつ試す場合は ``--limit 10`` などを付けて実行します。dry-run は変換候補件数、apply は変換成功件数が
   制限値に達するまで処理するため、対象の範囲が一致しないことがあります。
   成功件数とエラーの有無を確認し、検証した添付が未処理に戻っていないことを確認します。
   移行では原本と完全展開した内容の SHA-256 と論理サイズを照合します。照合できるのは
   移行直前の現物との一致で、元のアップロード時にさかのぼって正しさを証明するものではありません。
   念のため代表例を CLI でエクスポートし、移行前に取得した内容・サイズとも照合してください。
   サイズ不一致や原本欠落など、変換前の検査で見つかった添付は変更せずに ``ERROR`` として報告し、残りの添付の
   変換を続けます。ディスク不足、保存や照合など、変換処理自体に失敗した場合はその添付で中止します。
   どちらの場合もコマンドは非ゼロの終了コードで終了します。エラーがあれば、サービスを止めたままログと
   復旧用ファイルを保全します。エラーや未解決の復旧記録がないことを確認するまで変換を再開せず、下の復旧手順を参照してください。
4. 既に変換済みの添付を旧保存形式へ戻す場合も、まずバックアップを検証し、書込みを止めて実行します。

   .. code-block:: sh

      "$admin" "$env" attachment decompress --dry-run
      "$admin" "$env" attachment decompress --apply

   旧形式のファイルが元のパスに残っている場合は上書きせず中止します。未解決の復旧記録を解消してください。
   新規保存の圧縮を無効にした場合も、POSIX 環境でハードリンクを作れないファイルシステムでは、
   圧縮済み添付を未圧縮の同名添付でオンライン置換できないことがあります。
   先に書込みを止めて ``decompress`` で未圧縮へ戻してから置換してください。

   ``compression_enabled = false`` は復元手順ではありません。旧 Trac・旧 Python に戻すには、
   旧版用の仮想環境と、更新前の DB（旧スキーマ）と files を一組で復元してください。
   更新後に追加・変更されたデータがあれば、切戻し前にその一式も別途保存し、差分を扱う方針を決めます。

.. _attachment-recovery:

添付変換の中断・復旧
---------------------------------------

添付の切替処理に失敗した場合は、新旧の保存ファイルと復旧記録が残ることがあります。
添付変換は未解決の復旧記録がある場合、先に復旧するよう求めて中止します。
管理者は全書込みを停止し、現在の DB と files のバックアップを別に取り、ログとともに保全してください。
復旧コマンドを使う場合も、対象環境を正しく指定します。

.. code-block:: sh

   "$admin" "$env" attachment recover --dry-run

DB が保持する新旧の管理情報、ファイルの SHA-256 と同一性を照合できる記録だけが復旧の対象です。
dry-run の結果を確認してから、必要な復旧を実施します。

.. code-block:: sh

   "$admin" "$env" attachment recover --apply
   "$admin" "$env" attachment recover --dry-run

結果にエラーがなく、添付の内容と件数が正しいことを確認してから変換または通常運用に戻ります。
状態を特定できない記録は保持され、コマンドは非ゼロの終了コードで終了します。
また、DB に参照されていない保存ファイルや一時ファイルは自動削除せず報告します。
復旧記録の作成前に停止した場合には、添付ディレクトリ内の ``.zstd-reverse-*`` や従来の
``.replace-*`` 等の作業・復旧データも残る可能性があるため、保全して DB と照合します。
終了コードが 0 でも未参照ファイルの報告があれば、原因と復旧の要否を確認してください。
既存チケット等への通常の添付追加は、DB の書込み前に一時ファイル上でコピー・圧縮・展開照合を済ませます。
準備中の強制停止で残った ``.trac-upload-*`` は未公開の一時データです。``attachment recover --dry-run``
で確認できます。整合したバックアップを作るため、``hotcopy`` はこの準備中のデータをコピーしません。
新規チケットと添付をまとめて作成する場合など、呼出し元がすでに書込みを始めている場合は、
チケットと添付を一緒に確定するため、そのトランザクションを途中では解放しません。
推測による削除・改名・上書きは行わないでください。
復旧できない場合は書込み停止を続け、DB と files の同時点バックアップからの復元を検討します。

再起動と確認
------------------------

OS 管理者がサービスを起動し、状態とログを確認します。

.. code-block::

   sudo systemctl start trac.service
   sudo systemctl status trac.service
   sudo journalctl -u trac.service -n 50

公開 URL でログイン、チケット閲覧・登録、添付ファイル、日本語表示、利用中のプラグインを確認します。
復旧が必要な場合はサービスを止め、旧バージョンの実行環境と更新前のプロジェクト・データベースを
セットで復元してから起動します。

旧バージョン固有の移行作業は、
`アップグレード原文（英語） <https://github.com/updateit-co-jp/editroom-tracmoon/blob/main/UPGRADE.rst>`__
も参照してください。
