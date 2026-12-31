Release Notes for trac moon 1.8
===============================

Attachment storage (new in this source revision)
-------------------------------------------------

The release that introduces attachment compression requires Python 3.14 or
later with the standard-library ``compression.zstd`` module. New attachments
are eligible for lossless zstd storage by default. Existing attachments remain
readable; neither upgrading nor changing ``[attachment]`` options rewrites
them. To opt out for subsequent writes, set ``compression_enabled = false``.
Plugins or integrations that open ``Attachment.path`` directly must be
checked: for compressed attachments the path identifies the physical zstd
representation, not the original bytes. Use ``Attachment.open()`` for
content and ``Attachment.size`` for logical size. Plugins must not change the
``attachment`` table with SQL or move or remove the files themselves: a
compressed attachment would become unavailable, or its compressed data would
be served. Use ``Attachment.move()``, ``reparent_all()`` and ``delete()``.
The ``size`` passed to ``Attachment.insert()`` must be the number of bytes
which can be read from the stream. A different or omitted size is refused,
whether or not the attachment is compressed. Disable compression before
enabling incompatible plugins, and explicitly reverse existing compressed
attachments if needed. Run conversion and recovery as the Trac service's
operating-system user because the storage directory is private to that user.
Before updating Python or the database, stop all writers, take a consistent
backup of the database and files and test restoring it separately. For an
older Trac binary, restore the matching pre-upgrade database and files
together; disabling new compression does not make the older binary compatible.
See the `upgrade guide <https://updateit-co-jp.github.io/editroom-tracmoon/upgrade.html>`__
for the administrative migration and recovery procedure.

Upgrade notice for tracd Digest authentication
----------------------------------------------

If your reverse proxy strips a public path prefix before forwarding requests
to ``tracd``, configure ``--digest-public-url`` when upgrading. Without this
setting, Digest sign-in through that proxy fails after the upgrade.

For example, if the proxy forwards ``https://trac.example.org/trac/login`` to
``/login``, add ``--digest-public-url=https://trac.example.org/trac`` to the
``tracd`` startup arguments. The proxy must preserve the remaining path and
query string. Include only the stripped prefix in the public URL. For a prefix
that remains in the forwarded path, keep using ``--base-path``.

Security update of docutils
---------------------------

Rendering reStructuredText now requires docutils 0.23.1 or later. Earlier
versions do not escape the alternate text of some images (CVE-2026-144966),
which allows users who can write reStructuredText to run scripts in the
browsers of other users.

Upgrading Trac without its ``rest`` extra does not upgrade an existing
docutils. If docutils is installed in the environment that runs Trac, upgrade
it with ``python -m pip install --upgrade "docutils>=0.23.1"`` and restart
Trac. The offline bundle includes a fixed version.

Authentication cookie storage
-----------------------------

Run ``trac-admin <environment> upgrade`` before serving requests with this
version. The upgrade hashes stored authentication cookies and preserves
existing sessions. Earlier database backups may still contain the original
cookie values.

Upgrade notice for authenticated SMTP, Basic authentication and form limits
---------------------------------------------------------------------------

Before upgrading an existing Trac environment, review the following changes:

* Authenticated SMTP to a non-loopback server requires ``[notification]
  use_tls = true``. If the old configuration uses authentication without
  TLS, notifications will fail. Use a server that supports STARTTLS or a
  suitable local relay; do not send credentials over plaintext to a
  remote server.
* With ``[notification] use_tls = true``, Trac now verifies the SMTP
  server's certificate and hostname, with or without authentication.
  Trac 1.6 did not, so notifications that work today will fail if the
  server uses a self-signed certificate or a private CA that is not
  trusted, or if ``smtp_server`` does not match a name in the
  certificate, for example because it is an IP address. Add the
  certificate or CA to the trust store used by Python, for example with
  the ``SSL_CERT_FILE`` environment variable of the Trac process, and
  set ``smtp_server`` to a name in the certificate.
* Trac's built-in Basic authentication no longer accepts unsalted SHA-1
  ``{SHA}`` htpasswd entries. Before upgrading, re-register the affected
  users' passwords with bcrypt (for example, ``htpasswd -B -C 10
  /path/to/htpasswd username``) and ensure the authentication dependencies
  passlib and bcrypt<4.1.0 are installed. This applies to Trac's own
  htpasswd verifier, not authentication delegated to a web server.
* Form submissions have two size settings. ``[trac] max_urlencoded_body_size``
  limits the complete URL-encoded body (default: 8388608 bytes, 8 MiB).
  For multipart forms, the same setting limits only the combined bytes of
  text fields spooled to disk by the parser. Text fields kept in memory
  and uploaded files do not count toward that sum.
  ``[trac] max_multipart_body_size`` limits the entire multipart body
  (default: 134217728 bytes, 128 MiB), including all fields, files and
  encoding overhead. Exceeding either setting returns HTTP 413.
  For larger uploads, also check the per-file ``[attachment] max_size``
  and the reverse-proxy limit.

Test login, notification delivery and upload sizes in the migration
rehearsal before restoring production access.

Removal of jQuery and jQuery UI
-------------------------------

trac moon no longer ships or loads jQuery, jQuery UI and the jQuery UI
Timepicker. This intentionally ends the compatibility with plugins for the
original Trac, such as those from trac-hacks.org, whose scripts rely on them.

* The globals ``jQuery`` and ``$`` and all the jQuery functions added by Trac,
  such as ``$.fn.enableFolding`` and ``$.loadScript``, are gone. Replace them in
  ``site_head.html`` and in your plugins by standard DOM functions or by the
  functions of the global ``Trac`` object defined in ``trac.js``.
* ``Chrome.add_jquery_ui()`` and the ``jquery_noconflict`` property of request
  handlers are gone. Use ``Chrome.add_date_picker()`` for date fields.
* The options ``jquery_location``, ``jquery_ui_location`` and
  ``jquery_ui_theme_location`` in the ``[trac]`` section have no effect and can
  be removed from ``trac.ini``.
* The ``get_*_jquery_ui()`` functions in ``trac.util.datefmt`` are renamed to
  ``get_*_date_picker()``.
* ``insertNearReplyToDescription()`` and ``insertNearReplyToComment()`` in the
  ticket view expect a DOM node.

Attachment replacement recovery
-------------------------------

Replacement uploads stage the new file before updating the existing attachment.
If the database commit fails after the file has been switched, Trac restores
the old file once the database confirms that the old record is still current,
for example when a SQLite database was locked. If that cannot be confirmed,
Trac keeps both versions and the old database metadata, and requests
administrator assistance rather than reporting a successful upload or
overwriting a potentially committed update.

The server log identifies the retained ``.replace-*`` directory in the
attachment's storage directory. It contains ``original`` (if the previous file
existed) and ``metadata.json`` (the previous attachment record and attempted
new timestamp). Stop writes to the affected Trac environment, back up both
versions and the database, and compare the current attachment record with the
manifest before deciding whether to keep the replacement or recover the old
file and metadata. Only remove this recovery directory once the record and
file content have been checked. An interrupted replacement may also leave
such a directory behind. Do not expose these recovery files as web resources.
