MCP を有効化して運用する
================================

MCP は、Codex CLI などから Trac のチケット、コメント、Wiki を読み取るための任意機能です。
**既定は無効です。新規導入や本家 Trac 1.6.x からの移行では有効化しません。**
標準の Web 画面が動作してから、必要なプロジェクトだけで設定します。MCP のためのデータベース移行は不要です。

MCP が提供するのは読み取りだけです。チケットの更新、添付ファイルの取得、Wiki マクロの実行はできません。
Trac の閲覧権限はそのまま適用され、検索の対象はチケットの件名・本文と Wiki の名前・現行本文です。
コメントはチケットを指定して一覧を取得でき、全文検索の対象にはなりません。

1. 対応版と認証方式を確認する
--------------------------------------------

- MCP を収録した trac moon の wheel を使います。tracd の場合は、MCP の Basic 認証に対応した版を選びます。
  古い版の ``tracd --basic-auth`` は ``/login`` を対象とします。
- MCP の接続先は、プロジェクトの公開 URL の末尾に ``/mcp`` を付けた URL です。
- 本番は HTTPS を使います。MCP は、認証済みの WSGI の ``REMOTE_USER`` と Trac の認証結果の一致を確認します。
  Trac のログイン Cookie だけでは接続できません。
- 社内ネットワークなどで HTTPS を使えない場合は、後述の「HTTPS を使えない閉じたネットワークで使う場合」の設定で、
  HTTP のまま接続できます。

2. MCP の URL を保護する
--------------------------------------------

tracd と Apache2 リバースプロキシ
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

`標準のインストール手順 <install.html>`__ と `HTTPS 公開ガイド <https.html>`__ の構成では、
tracd が既存の ``--basic-auth`` の認証ファイルを再利用します。MCP を有効にしたプロジェクトの
``/mcp`` に Basic 認証を適用し、認証した利用者名を Trac に渡します。
プロジェクト名を指定した認証設定が優先され、個別の設定がなければ ``*`` の設定を使います。
tracd の認証による MCP の保護は Basic 認証のみです。Digest 認証の設定では MCP に接続できません。

Apache2 が同じホストで TLS を終端する場合は、systemd の ``ExecStart`` に
``--mcp-trust-loopback-proxy`` を追加します。次は複数プロジェクトを公開する起動引数の例です。

.. code-block:: sh

   tracd --hostname 127.0.0.1 --port 8000 --base-path /trac \
     --basic-auth '*,/var/trac/.htpasswd,trac' \
     --mcp-trust-loopback-proxy --env-parent-dir /var/trac/projects

Apache2 の 443 番の仮想ホストで、公開パス ``/trac/`` をそのまま tracd に渡します。
``mod_headers`` を有効にし、MCP への ``X-Forwarded-Proto`` をプロキシで上書きします。
クライアントの ``Authorization`` は tracd に転送します。Apache2 に MCP 用の認証設定を追加する必要はありません。

.. code-block:: apache

   ProxyPreserveHost On
   ProxyPass        /trac/ http://127.0.0.1:8000/trac/
   ProxyPassReverse /trac/ http://127.0.0.1:8000/trac/

   <LocationMatch "^/trac/[^/]+/mcp$">
       RequestHeader set X-Forwarded-Proto "https"
   </LocationMatch>

既存の ``ProxyPass`` がこのパスを転送している場合は、その設定を利用します。
80 番は HTTPS へのリダイレクトに使い、バックエンドはループバックに限定します。このオプションを使う場合、
同じホストで tracd に直接接続できるプロセスは信頼境界の内側に置きます。
``/mcp`` 以外にもプロキシが ``X-Forwarded-Proto`` を付けて転送する場合は、クライアントが送った値をそのまま通さず、プロキシで設定した値に置き換えてください。
tracd 自身が ``--protocol https`` で TLS を終端する場合、プロキシ信頼オプションは不要です。
`Apache の RequestHeader の資料 <https://httpd.apache.org/docs/2.4/mod/mod_headers.html#requestheader>`__ も参照してください。

systemd ユニットを編集した場合は ``sudo systemctl daemon-reload`` の後に Trac サービスを再起動します。
Apache2 は ``sudo apache2ctl configtest`` の成功後に再読み込みします。
この例の ``project-a`` の ``base_url`` は ``https://trac.example.com/trac/project-a``、
接続先は ``https://trac.example.com/trac/project-a/mcp`` です。

``--mcp-trust-loopback-proxy`` が対象とする構成は、Apache2 などの TLS 終端プロキシが **tracd と同じホスト**\ にあり、
ループバック経由で接続する場合です。tracd の ``--hostname`` は ``127.0.0.1``、``::1``、``localhost`` のいずれかに限ります。
信頼するのは、接続元（``REMOTE_ADDR``）がループバックのときの ``X-Forwarded-Proto: https`` だけで、
``X-Forwarded-For`` などは参照しません。別のホストにあるプロキシや、複数段のプロキシからの転送には対応しません。
その場合は、tracd 自身の ``--protocol https`` か、Apache + mod_wsgi の構成を使ってください。

HTTPS を使えない閉じたネットワークで使う場合
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

TLS を用意できない社内ネットワークでは、環境ごとに平文の HTTP を明示的に許可できます。
認証情報と本文が暗号化されずに流れるため、通信経路を信頼できる場合に限って使ってください。既定では無効です。
対象プロジェクトの ``trac.ini`` に、``http://`` の ``base_url`` と次の設定を追加します。

.. code-block:: ini

   [components]
   tracopt.mcp.web_ui.* = enabled

   [trac]
   base_url = http://trac.example.com/trac/project-a

   [trac-mcp]
   enabled = true
   allow_insecure_http = true

``base_url`` が ``https://`` の環境では、この設定を有効にしても HTTP の接続は拒否されます。
この構成ではプロキシ信頼オプションは不要です。tracd の ``--basic-auth`` が ``/mcp`` に Basic 認証を適用し、
接続先は ``http://trac.example.com/trac/project-a/mcp`` です。

Apache + mod_wsgi
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Apache が HTTPS と mod_wsgi の両方を担当し、対象の Trac がすでに ``/project-a`` に割り当てられている場合の例です。
認証に使うファイルは実環境のものに置き換えます。既存の LDAP や SSO を使う場合は、
下の Basic 認証に置き換えず、既存の認証が ``/mcp`` にも適用されるように設定してください。

.. code-block:: apache

   <LocationMatch "^/project-a/mcp$">
       AuthType Basic
       AuthName "Trac MCP"
       AuthBasicProvider file
       AuthUserFile /etc/trac/htpasswd
       AuthMerging And
       Require valid-user
   </LocationMatch>

この断片は、対象 URL に既存の許可条件と本人認証の両方を適用する例です。
Apache の既定の ``AuthMerging Off`` では、認可条件をこの節に書くと前の節の条件が置き換わる場合があります。
例の ``AuthMerging And`` は、Apache の設定の適用順で直前に有効な認可条件と組み合わせます。
既存の IP 制限やグループ制限が実際に適用されるか確認し、複数の制限がある場合は、必要な条件を
同じ節の ``<RequireAll>`` にまとめるなどして保持してください。
`Apache の AuthMerging の仕様 <https://httpd.apache.org/docs/2.4/mod/mod_authz_core.html#authmerging>`__ も参照してください。

Apache では ``sudo apache2ctl configtest`` の成功後に ``sudo systemctl reload apache2`` で反映します。
構文チェックだけで済ませず、許可された本人が接続でき、資格情報があっても既存の許可範囲外では接続できないことを検証します。
Apache が認証した利用者名は mod_wsgi が ``REMOTE_USER`` として渡すため、資格情報そのものを Trac に渡す必要はありません
（`mod_wsgi の認証資料 <https://modwsgi.readthedocs.io/en/master/user-guides/access-control-mechanisms.html#http-user-authentication>`__）。
リバースプロキシを経由する場合は、入口で認証するだけでなく、最終的な WSGI で本人名と HTTPS が認識されることを確認します。

3. 対象環境の trac.ini を変更する
--------------------------------------------

対象の ``conf/trac.ini`` を控えとして保存し、既存の各セクションに次の項目を追記または変更します。
たとえばプロジェクトごとに ``conf/trac.ini`` がある構成では、共通の継承設定ではなく対象環境のファイルで有効化します。
``base_url`` には ``/mcp`` を付けません。``debug_sql = true`` の環境では MCP は動作しません。

.. code-block:: ini

   [trac]
   base_url = https://trac.example.com/project-a
   debug_sql = false

   [components]
   tracopt.mcp.web_ui.* = enabled

   [trac-mcp]
   enabled = true
   max_page_size = 50
   max_request_bytes = 32768
   max_response_bytes = 262144
   request_timeout = 20
   max_concurrent_requests = 4
   audit_log = true

編集後、Trac を実行しているサービスまたは WSGI ワーカーを運用手順に従って再読み込みし、変更を反映します。
ブラウザーなどから ``Origin`` が送られる場合は、``base_url`` と同じスキーム・ホスト・ポートである必要があります。

4. Codex CLI から確認する
--------------------------------------------

`Codex の MCP 設定 <https://learn.chatgpt.com/docs/extend/mcp?surface=cli>`__ に従って、
利用者の ``~/.codex/config.toml`` に接続先を追加します。
次の例は ``Authorization`` ヘッダーを受け取る構成です。URL は対象プロジェクトに合わせます。

.. code-block:: toml

   [mcp_servers.trac-mcp]
   url = "https://trac.example.com/trac/project-a/mcp"
   env_http_headers = { Authorization = "TRAC_MCP_AUTHORIZATION" }

``TRAC_MCP_AUTHORIZATION`` には、認証入口が受け取るヘッダーの値を、承認済みの秘密情報管理手段で渡します。
Basic 認証では ``Basic`` と半角スペース 1 つに続けて ``利用者名:パスワード`` を Base64 化した値を渡します。
共有設定、Git、履歴、チャットに値を書かないでください。この機能自体は OAuth のログインやトークン発行を提供しません。

1. Codex の ``/mcp`` に ``trac_search``、``trac_get_ticket``、
   ``trac_list_ticket_comments``、``trac_get_wiki_page`` が表示されることを確認します。
2. テストデータでチケットの検索・本文取得・コメント取得・Wiki の取得を試します。
   権限が異なる2人で同じ対象を開き、MCP と Web 画面で閲覧の可否が一致することを確認します。
   認証情報がない状態では取得できず、ほかの Trac 環境では意図せず有効になっていないことも確認します。
3. 本番データを読む前に、クライアントが検索結果や本文を送るモデルの接続先とログ・トレースの設定を確認します。
   Trac や Codex CLI が手元で動いていても、推論までローカルで行われるとは限りません。

5. 監視と切り戻し
--------------------------------------------

監査ログには利用者・結果・件数・処理時間などが記録されます。管理者に閲覧を限定し、
Web サーバーやプロキシでも認証情報やリクエスト本文を記録しないようにします。
``max_concurrent_requests`` は環境・ワーカー単位です。``request_timeout`` は実行中の DB クエリを中断しないため、
必要に応じて入口でのレート制限・タイムアウトや DB 側のクエリの実行上限も設定します。

- **401**: MCP の URL が認証対象か、``REMOTE_USER`` が Trac の利用者名と一致するかを確認します。
- **403**: HTTPS が WSGI に伝わっているか、``Origin`` と ``base_url`` のオリジンが一致するかを確認します。
- **404**: コンポーネントと ``enabled`` の両方、環境パスと ``/mcp`` を確認します。
- **405**: URL をブラウザーで直接開いてもツールの接続確認にはなりません。MCP クライアントは JSON を POST します。
- **429 / 503**: 429 は同時実行上限、503 は ``base_url`` の設定や ``debug_sql`` を確認します。

停止する場合は対象環境の ``[trac-mcp]`` を ``enabled = false`` に戻し、ワーカーを再読み込みします。
認証を通したクライアントからも MCP が使えず、標準の Web 画面は従来どおり使えることを確認します。
MCP 用に追加した Web サーバー設定や資格情報が不要になった場合は、ほかの用途に影響しない範囲で撤去します。

`実装仕様と設定の詳細 <https://github.com/updateit-co-jp/editroom-tracmoon/blob/main/doc/trac-mcp.md>`__
