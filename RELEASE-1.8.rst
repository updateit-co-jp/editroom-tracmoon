Release Notes for trac moon 1.8
===============================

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

Authentication cookie storage
-----------------------------

Run ``trac-admin <environment> upgrade`` before serving requests with this
version. The upgrade hashes stored authentication cookies and preserves
existing sessions. Earlier database backups may still contain the original
cookie values.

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
