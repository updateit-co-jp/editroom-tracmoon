Enable and operate MCP
======================

MCP is an optional way for clients such as Codex CLI to read Trac tickets, comments and Wiki pages.
**It is disabled by default. Do not enable it during a new installation or a migration from upstream Trac 1.6.x.**
Once the standard web UI is working, configure it only for projects that need it. MCP requires no database migration.

MCP provides read-only access. It cannot update tickets, retrieve attachments or execute Wiki macros.
Trac's view permissions still apply. Search covers ticket summaries and descriptions, and Wiki page names and current page contents.
You can list comments for a specific ticket, but they are not included in full-text search.

1. Check the version and authentication method
----------------------------------------------

- Use a trac moon wheel that includes MCP. If you use tracd, choose a version that supports Basic authentication for MCP.
  Older versions of ``tracd --basic-auth`` apply it to ``/login``.
- The MCP endpoint is the project's public URL with ``/mcp`` appended.
- Use HTTPS in production. MCP checks that the authenticated WSGI ``REMOTE_USER`` matches the user authenticated by Trac.
  A Trac login cookie alone is not sufficient.
- If HTTPS is unavailable on an internal network, the settings described under “Use HTTP on a closed network without HTTPS” below let you connect over HTTP.

2. Protect the MCP URL
----------------------

tracd with an Apache2 reverse proxy
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

In the configuration in the `installation guide <install.html>`__ and `HTTPS guide <https.html>`__, tracd reuses the existing ``--basic-auth`` credentials file.
It applies Basic authentication to ``/mcp`` for MCP-enabled projects and passes the authenticated username to Trac.
A project-specific authentication setting takes precedence; otherwise tracd uses the ``*`` setting.
tracd supports only Basic authentication for MCP. A Digest authentication configuration will not allow an MCP connection.

If Apache2 terminates TLS on the same host, add ``--mcp-trust-loopback-proxy`` to the systemd ``ExecStart`` command.
Here are example startup arguments for serving multiple projects:

.. code-block:: sh

   tracd --hostname 127.0.0.1 --port 8000 --base-path /trac \
     --basic-auth '*,/var/trac/.htpasswd,trac' \
     --mcp-trust-loopback-proxy --env-parent-dir /var/trac/projects

In the Apache2 virtual host for port 443, pass the public path ``/trac/`` through to tracd unchanged.
Enable ``mod_headers`` and overwrite ``X-Forwarded-Proto`` at the proxy for MCP requests.
Forward the client's ``Authorization`` header to tracd. No separate MCP authentication configuration is needed in Apache2.

.. code-block:: apache

   ProxyPreserveHost On
   ProxyPass        /trac/ http://127.0.0.1:8000/trac/
   ProxyPassReverse /trac/ http://127.0.0.1:8000/trac/

   <LocationMatch "^/trac/[^/]+/mcp$">
       RequestHeader set X-Forwarded-Proto "https"
   </LocationMatch>

If your existing ``ProxyPass`` already forwards this path, use it. Use port 80 to redirect to HTTPS and restrict the backend to loopback.
When enabling this option, treat processes that can connect to tracd directly on the same host as trusted.
If the proxy also forwards ``X-Forwarded-Proto`` on paths other than ``/mcp``, replace the incoming value at the proxy instead of forwarding the client's value.
If tracd terminates TLS itself with ``--protocol https``, you do not need the proxy trust option.
See also `Apache's RequestHeader documentation <https://httpd.apache.org/docs/2.4/mod/mod_headers.html#requestheader>`__.

If you edited a systemd unit, run ``sudo systemctl daemon-reload`` and restart the Trac service.
Reload Apache2 after ``sudo apache2ctl configtest`` succeeds.
For ``project-a`` in this example, the ``base_url`` is ``https://trac.example.com/trac/project-a`` and the endpoint is ``https://trac.example.com/trac/project-a/mcp``.

Use ``--mcp-trust-loopback-proxy`` only when the proxy terminating TLS (such as Apache2) is **on the same host as tracd** and connects over loopback.
The tracd ``--hostname`` must be ``127.0.0.1``, ``::1`` or ``localhost``.
Only ``X-Forwarded-Proto: https`` from a loopback peer (``REMOTE_ADDR``) is trusted; headers such as ``X-Forwarded-For`` are ignored.
Forwarding from another host or through multiple proxies is unsupported. Use tracd's own ``--protocol https`` or Apache with mod_wsgi instead.

Use HTTP on a closed network without HTTPS
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

On an internal network without TLS, you can explicitly allow plain HTTP per environment. Credentials and content travel unencrypted:
use this only when you trust the entire network path. The option is disabled by default.
Set an ``http://`` URL for ``base_url`` and add the following settings to the target project's ``trac.ini``:

.. code-block:: ini

   [components]
   tracopt.mcp.web_ui.* = enabled

   [trac]
   base_url = http://trac.example.com/trac/project-a

   [trac-mcp]
   enabled = true
   allow_insecure_http = true

If ``base_url`` uses ``https://``, HTTP connections are rejected even with this option enabled.
No proxy trust option is needed here. tracd's ``--basic-auth`` protects ``/mcp`` with Basic authentication,
and the endpoint is ``http://trac.example.com/trac/project-a/mcp``.

Apache + mod_wsgi
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

In this example Apache handles both HTTPS and mod_wsgi, and the Trac environment is already mapped to ``/project-a``.
Use your actual authentication file. If you already use LDAP or SSO, keep it instead of switching to the Basic authentication example:
configure the existing authentication to cover ``/mcp`` too.

.. code-block:: apache

   <LocationMatch "^/project-a/mcp$">
       AuthType Basic
       AuthName "Trac MCP"
       AuthBasicProvider file
       AuthUserFile /etc/trac/htpasswd
       AuthMerging And
       Require valid-user
   </LocationMatch>

This snippet applies both existing access restrictions and user authentication to the URL.
With Apache's default ``AuthMerging Off``, authorization rules in this section may replace those in preceding sections.
Here, ``AuthMerging And`` combines the new rules with the immediately preceding applicable authorization rules in Apache's configuration order.
Verify that the existing IP or group restrictions actually apply. If there are several, preserve all necessary conditions, for example by grouping them in one ``<RequireAll>`` in the same section.
See `Apache's AuthMerging documentation <https://httpd.apache.org/docs/2.4/mod/mod_authz_core.html#authmerging>`__.

After ``sudo apache2ctl configtest`` succeeds, run ``sudo systemctl reload apache2``.
Do not rely on the syntax check alone: test both that an authorized person can connect and that valid credentials do not allow access outside the existing restrictions.
mod_wsgi passes the username authenticated by Apache as ``REMOTE_USER``; the credentials themselves need not be passed to Trac
(`mod_wsgi authentication documentation <https://modwsgi.readthedocs.io/en/master/user-guides/access-control-mechanisms.html#http-user-authentication>`__).
If a reverse proxy is involved, authenticating at the entry point is not enough: verify that WSGI sees both the username and HTTPS.

3. Edit trac.ini for the target environment
-------------------------------------------

Back up the target ``conf/trac.ini``. Add or change the following options in the existing sections.
For example, if each project has its own ``conf/trac.ini``, enable MCP for the target environment, not in shared inherited settings.
Do not append ``/mcp`` to ``base_url``. MCP does not work with ``debug_sql = true``.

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

Reload the service running Trac or the WSGI workers according to your deployment procedure.
If a browser or another client sends an ``Origin`` header, its scheme, host and port must match ``base_url``.

4. Verify access from Codex CLI
-------------------------------

Following the `Codex MCP configuration guide <https://learn.chatgpt.com/docs/extend/mcp?surface=cli>`__, add the endpoint to the user's ``~/.codex/config.toml``.
This example is for a deployment that accepts an ``Authorization`` header. Use the URL for your project.

.. code-block:: toml

   [mcp_servers.trac-mcp]
   url = "https://trac.example.com/trac/project-a/mcp"
   env_http_headers = { Authorization = "TRAC_MCP_AUTHORIZATION" }

Use an approved secret-management mechanism to set ``TRAC_MCP_AUTHORIZATION`` to the header value expected at the authentication entry point.
For Basic authentication, the value is ``Basic`` followed by one ASCII space and the Base64 encoding of ``username:password``.
Do not put this value in shared settings, Git, command history or chat. This feature does not provide OAuth login or issue tokens.

1. In Codex, check that ``/mcp`` lists ``trac_search``, ``trac_get_ticket``, ``trac_list_ticket_comments`` and ``trac_get_wiki_page``.
2. Using test data, search for a ticket and retrieve its description, its comments and a Wiki page.
   Have two users with different permissions open the same resource and verify that MCP allows or denies access just as the web UI does.
   Verify that unauthenticated users cannot retrieve data and that MCP is not inadvertently enabled for other Trac environments.
3. Before reading production data, check which model endpoint the client sends search results and content to, as well as its logging and tracing settings.
   Even when Trac and Codex CLI run locally, inference need not take place on the same machine.

5. Monitor or disable MCP
-------------------------

The audit log records the user, result, count and processing time, among other fields.
Restrict access to administrators. Configure web servers and proxies not to log credentials or request bodies either.
``max_concurrent_requests`` applies per environment and worker. ``request_timeout`` does not interrupt a running database query;
if needed, also configure rate limits and timeouts at the entry point and query execution limits in the database.

- **401**: Confirm that authentication covers the MCP URL and that ``REMOTE_USER`` matches the Trac username.
- **403**: Confirm that WSGI sees HTTPS and that ``Origin`` matches the origin of ``base_url``.
- **404**: Check both the component and ``enabled`` setting, the environment path and ``/mcp``.
- **405**: Opening the URL in a browser is not an MCP connection test. MCP clients POST JSON.
- **429 / 503**: For 429 check the concurrency limit; for 503 check ``base_url`` and ``debug_sql``.

To disable MCP, set ``enabled = false`` in the target environment's ``[trac-mcp]`` section and reload the workers.
Check that even authenticated clients cannot use MCP, and that the normal web UI still works.
If the additional web-server configuration or credentials are no longer needed, remove them without affecting other uses.

`Implementation and configuration details (Japanese) <https://github.com/updateit-co-jp/editroom-tracmoon/blob/main/doc/trac-mcp.md>`__
