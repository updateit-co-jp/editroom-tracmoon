Migrating from upstream Trac 1.6.x
==================================

We started this fork to address security issues we encountered while continuing to use upstream Trac 1.6,
and to make necessary fixes and development progress without waiting for upstream releases.
This page describes how to migrate a project running on Edgewall Trac 1.6.x to the 1.8 series of the fork,
preserving ticket numbers, Wiki history, attachments and permissions.
For passwords, you can retain compatible existing credentials or re-register only the users who will continue using the new system.
Direct migration from upstream Trac 1.4 is not supported.

This migration procedure does not enable MCP or public search for unauthenticated users.
Permissions from the old environment are carried over, so migration alone does not revoke search permissions already granted to unauthenticated users.
Before switching over, check whether search is available without logging in.
Post-migration configuration changes are described separately in the `MCP operations guide <mcp.html>`__ and the
`public search operations guide <public-search.html>`__.

Assumed environment
-------------------

The following configuration is used as the starting point for Trac 1.6.
Adjust the procedure to suit your own environment if it differs.

- **Old environment**: Ubuntu 22.04, Trac 1.6 and Subversion (installed with apt).
  Trac is installed directly into the OS Python and served via Apache and mod_wsgi.
  Authentication uses Apache htpasswd; the database is SQLite, with multiple projects.
- **New environment**: Ubuntu 26.04, trac moon 1.8, Subversion (built from source), and Python 3.14 managed by uv.
  Trac runs continuously under systemd using ``tracd``, and Apache acts only as a reverse proxy.

Changes from the old environment to the new one
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. list-table::
   :header-rows: 1
   :widths: 14 24 28 34

   * - Item
     - Old environment
     - New environment
     - Impact on migration
   * - OS
     - Ubuntu 22.04
     - Ubuntu 26.04
     - The OS-provided Python, Apache and library versions all change.
       Reinstall the required packages on the new host (step 0).
   * - Trac
     - Edgewall Trac 1.6.x
     - trac moon 1.8 (distributed as a wheel)
     - Upgrade the Trac data area (database and Wiki) (step 4).
       Some old plugins may not work with the fork.
   * - Python
     - Trac installed directly into OS Python (installed with pip in ``dist-packages``)
     - Python 3.14 managed by uv and a dedicated virtual environment
     - Independent of OS Python. Place Python itself at a fixed path outside the home directory (step 2).
   * - Web serving
     - Apache mod_wsgi runs Trac inside Apache
     - ``tracd`` runs Trac; Apache acts only as a reverse proxy
     - Do not carry over WSGI scripts, mod_wsgi configuration or ``/chrome`` ``Alias`` directives (step 5).
   * - Authentication
     - Apache authenticates with htpasswd
     - ``tracd --basic-auth`` authenticates with the same htpasswd
     - Use the same realm as the old environment. Legacy formats such as DES crypt require ``passlib`` (step 5.3).
   * - Service user
     - The Apache service user owns the data
     - A dedicated ``trac`` user runs the service under systemd
     - Change ownership of the data to ``trac`` (step 4).
   * - Subversion
     - Installed with apt (1.14 series on Ubuntu 22.04). ``svnserve`` runs as root
     - Built from source (1.15 series). Installed in a version-specific directory and switched using ``current``.
       ``svnserve`` runs as a dedicated ``svn`` user
     - Transfer the repositories (FSFS) using ``hotcopy`` (step 3).
       Because ``svnserve`` uses a dedicated user, add the ``trac`` user to that group (step 2.2).
   * - Subversion Python bindings
     - apt's ``python3-subversion`` (for the OS Python)
     - Built separately for uv's Python
     - Build the bindings and make them accessible from the ``trac`` virtual environment (step 2.4).
   * - Static files
     - Served directly by Apache using ``Alias``
     - Served by ``tracd``
     - Do not carry over the old ``Alias`` directives to the new environment (steps 4 and 5.2).
   * - Database
     - SQLite
     - Same (SQLite)
     - Upgrade the schema using ``upgrade``. The database type does not change (step 4).
   * - Update method
     - Installed into OS Python using pip or similar
     - Replace the wheel and update the virtual environment
     - After migration, follow the `upgrade procedure <upgrade.html>`__.

.. note::

   This procedure reflects the portions verified in a migration trial using Ubuntu 26.04,
   Subversion 1.15.0 and Python 3.14 managed by uv.

   - **Verified in a real environment**: system-wide uv installation, shared Python location,
     obtaining the wheel and creating the virtual environment, building and importing the Subversion bindings,
     ``trac-admin upgrade`` and ``wiki upgrade``, running ``tracd`` under systemd, and logging in via an Apache reverse proxy.
   - **Not verified**: the results of the Subversion bindings tests (``make check-swig-py``),
     login with legacy DES crypt passwords, serving over HTTPS, and production cutover and rollback.
     Each relevant step indicates its verification status.

   If your environment differs, be sure to check it in a rehearsal.

0. Install the required packages on the new host
------------------------------------------------

First, install the packages required by the following steps as root on the new host.
They are for downloads and web serving (``curl``, ``ca-certificates``, ``apache2``, ``apache2-utils``, ``sqlite3``),
building Subversion (from ``build-essential`` through ``libmagic-dev``), and
the Python bindings (``swig``, ``py3c-dev``).
If you do not use Subversion, you can omit the last two groups.

.. code-block:: sh

   apt update
   apt install -y curl ca-certificates apache2 apache2-utils sqlite3 \
       build-essential pkg-config libtool \
       libapr1-dev libaprutil1-dev libexpat1-dev libsqlite3-dev zlib1g-dev \
       liblz4-dev libutf8proc-dev libserf-dev libssl-dev libsasl2-dev libmagic-dev \
       swig py3c-dev

1. Inspect the source environment
---------------------------------

Locate the ``trac-admin`` executable actually used by the old service and the Trac environment directory.
The environment directory contains ``conf/trac.ini``. With package installations or mod_wsgi,
also inspect service definitions and Apache's ``TRAC_ENV``, ``TRAC_ENV_PARENT_DIR`` and ``python-home`` settings.
Replace the paths below with those of your actual environment and run the commands as the OS user responsible for the old environment.

.. code-block:: sh

   old_admin=/opt/trac-1.6/bin/trac-admin
   old_env=/srv/trac/project
   "$old_admin" --version
   "$old_admin" "$old_env" permission list
   "$old_admin" "$old_env" repository list

- Check ``[trac] database`` and inherited configuration such as ``[inherit] file``.
  Record the connection destination and SQLite file location.
- Record the public URL, path prefix (e.g. ``/trac``), authentication method, usernames, realm, SMTP and integration jobs.
  If Apache, LDAP or SSO handles authentication, also check how the login name is passed to Trac.
  If Apache handles authentication, record ``AuthName`` (realm) and the location of ``AuthUserFile``.
  If the realm differs in the new environment, credentials saved by the browser will no longer be used.
- Record enabled plugins and versions from the administration interface, and locate ``plugins/``, shared plugins, templates,
  logos, custom CSS and Git/Subversion repositories. Save the old runtime's package list and configuration as well.
  **Old plugins written for Python 2 or Genshi do not work with this fork.** As jQuery and jQuery UI are no longer bundled,
  plugins and ``site_head.html`` that use them must also be rewritten. Decide whether each affected feature is required;
  disable unnecessary plugins and separately consider porting necessary ones to Python 3.
- If you use Subversion, check repository paths, UUIDs (``svnlook uuid``), whether hooks are enabled
  (whether ``hooks/`` contains files such as ``post-commit`` with no extension; ``.tmpl`` and ``.bk`` are inactive),
  and whether periodic jobs such as cron call ``trac-admin``.
- If you use htpasswd authentication, count the hash formats present without displaying the hashes.

  .. code-block:: sh

     awk -F: '{h=$2; if (h ~ /^\$apr1\$/) t="apr1"; else if (h ~ /^\$2[aby]\$/) t="bcrypt"; \
       else if (h ~ /^\{SHA\}/) t="sha1"; else if (length(h)==13) t="des-crypt"; else t="other"; c[t]++} \
       END {for (t in c) print t, c[t]}' /path/to/htpasswd

  If ``des-crypt``, ``bcrypt`` or ``sha256/512`` (counted as ``other``) are present, install ``passlib`` in step 2.
  Re-register ``sha1`` (``{SHA}``) passwords in step 5.
- Record representative tickets, old Wiki revisions, attachments, reports and repositories that open correctly.
  Compare what administrators, regular users and anonymous users can see after migration.

2. Prepare Python and the wheel for the fork
--------------------------------------------

The `installation procedure <install.html#uv-wheel>`__ installs uv in the ``trac`` user's home directory.
To build Subversion bindings for the same Python, this page uses a configuration in which
**uv is shared system-wide and Python itself is placed at a fixed location outside the home directory**.
This allows the binding build and the ``trac`` virtual environment to refer to the same Python.
Because it is independent of the OS's ``python3``, updates to OS Python have no effect.

2.1 Install uv system-wide
~~~~~~~~~~~~~~~~~~~~~~~~~~

Run as root.
``UV_NO_MODIFY_PATH=1`` tells the installer not to modify shell configuration files.

.. code-block:: sh

   curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="/usr/local/bin" UV_NO_MODIFY_PATH=1 sh
   uv --version
   which uv

Check that ``which uv`` points to ``/usr/local/bin/uv``. Update uv as root.
When running from a regular user account via ``sudo``, replace the final ``sh`` with ``sudo -E sh``.
To prepare for changes at the source, pin the version, for example with ``https://astral.sh/uv/<version>/install.sh``.

2.2 Prepare the service user and Python location
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

As root, create the ``trac`` user and a shared directory for uv's Python.
If another user (such as ``svn``) runs Subversion on the same host, add ``trac`` to that user's group,
because Trac reads Subversion repositories directly.

.. code-block:: sh

   getent passwd trac || useradd --create-home --home-dir /home/trac --shell /bin/bash trac
   passwd -l trac
   usermod -aG svn trac
   install -d -o trac -g trac -m 0755 /opt/uv-python

Switch to the ``trac`` user and fix the Python installation location with an environment variable.
Password login is disabled, so use ``sudo -iu trac`` to switch users.

.. code-block:: sh

   sudo -iu trac
   echo 'export UV_PYTHON_INSTALL_DIR=/opt/uv-python' >> ~/.profile
   export UV_PYTHON_INSTALL_DIR=/opt/uv-python

2.3 Download the wheel and create the virtual environment
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Review the release notes on `GitHub Releases <https://github.com/updateit-co-jp/editroom-tracmoon/releases>`__ and select the target wheel.
The repository is public, so it can be downloaded directly from the new host.
Replace the tag and filename with their actual values. Run as root.

.. code-block:: sh

   install -d -o trac -g trac /home/trac/udi-custom-trac
   cd /home/trac/udi-custom-trac
   TAG=vX.Y.Z.release
   WHEEL=trac-X.Y.Z-py3-none-any.whl
   curl -fLSs -O "https://github.com/updateit-co-jp/editroom-tracmoon/releases/download/${TAG}/${WHEEL}"
   chown trac:trac "$WHEEL"
   ls -l "$WHEEL"

With ``curl -f``, HTTP errors cause failure without creating the file, so incorrect tag names or filenames are detected here.
Next, create Python and the virtual environment as the ``trac`` user.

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

- Check that ``uv python find`` points under ``/opt/uv-python/``, not to OS Python.
  If ``uv python install`` warns that ``~/.local/bin`` is not in PATH, you can ignore it in this configuration because that directory is not used.
- Check that the displayed Trac version corresponds to the selected wheel.
- ``[markdown]`` also installs ``markdown-it-py``, allowing ticket descriptions and comments to be edited in Markdown
  (a feature not present in upstream Trac 1.6). No ``trac.ini`` setting is required.
  The storage format remains Trac Wiki, so migrated tickets can be edited by switching to Markdown.
  Verify with ``uv run --no-project python -c "import markdown_it"``.
- ``pytz`` is installed automatically as a required dependency of the Trac wheel.
  Check that named time zones, such as ``default_timezone`` in ``trac.ini`` and ``Asia/Tokyo`` in user preferences, remain valid after migration.
- ``passlib`` is needed if the old htpasswd contains DES crypt, SHA-256, SHA-512 or bcrypt.
  For bcrypt, install ``bcrypt<4.1.0`` as in the installation procedure.
  If you only have ``$apr1$``, it is not needed, but installing it is harmless.
- If authenticating with an external SMTP server, sending notifications with ``use_tls = true``, or allowing large attachments,
  also check the TLS and total form size limits described in the `upgrade procedure <upgrade.html>`__.
- SQLite is bundled with Python. For PostgreSQL, install ``psycopg2`` or ``psycopg2-binary`` in the same virtual environment;
  for MySQL, install ``PyMySQL``.

2.4 Build the Subversion Python bindings for uv's Python
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

This is only required if browsing Subversion repositories in Trac.
The required packages were installed in step 0. Build the bindings from Subversion source.

Build as an **administrator other than root**, and run only ``make install`` as root.
Running ``make check`` as root causes some tests to fail because permission checks are bypassed
(in our trial, the ``locks-test`` item failed as root but passed as a non-root user).
Avoid building as a service user such as ``trac``. If the build tree has been tampered with,
running ``make install`` as root can be dangerous.

.. code-block:: sh

   # As a non-root user
   UVPY=/opt/uv-python/cpython-3.14-linux-x86_64-gnu/bin/python3.14
   "$UVPY" --version
   ls "$("$UVPY" -c 'import sysconfig; print(sysconfig.get_paths()["include"])')/Python.h"

   VERSION=1.15.0
   PREFIX="/opt/subversion/${VERSION}-uvpy"
   ls -ld "$PREFIX"          # Must not exist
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

- ``UVPY`` is the symlink path returned by ``uv python find 3.14 --managed-python`` that does not include the patch number.
  This path remains unchanged when updating to another 3.14.x release.
- Check that the ``configure`` output does not contain "SWIG python disabled".
- The bindings need shared libraries, so ``--enable-static --disable-shared`` cannot be used.
- When rebuilding the same version of Subversion as an existing installation, use a different ``PREFIX`` rather than overwriting the existing installation.
  ``PREFIX`` is embedded in the shared library rpath; if you change it, start over from ``configure``.

Install as root and check that the bindings can be imported by uv's Python.

.. code-block:: sh

   # As root (in the same source tree as above)
   VERSION=1.15.0
   PREFIX="/opt/subversion/${VERSION}-uvpy"
   test ! -e "$PREFIX" && make install && \
   make install-swig-py swig_pydir="${PREFIX}/lib/svn-python/libsvn" swig_pydir_extra="${PREFIX}/lib/svn-python/svn"

   PYTHONPATH="${PREFIX}/lib/svn-python" /opt/uv-python/cpython-3.14-linux-x86_64-gnu/bin/python3.14 \
       -c 'import svn.core, svn.repos, svn.fs; print(svn.core.SVN_VER_NUMBER)'

The installation is successful if a version (e.g. ``b'1.15.0'``) is displayed.
Switch links such as ``current`` used by the running ``svnserve`` only after this check.
Add a ``.pth`` file to make the bindings usable from the ``trac`` virtual environment.

.. code-block:: sh

   # As the trac user
   cd ~/udi-custom-trac
   SITE=$(uv run --no-project python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
   echo /opt/subversion/current/lib/svn-python > "$SITE/svn.pth"
   uv run --no-project python -c 'import svn.core, svn.repos, svn.fs; print(svn.core.SVN_VER_NUMBER)'

.. note::

   Building, installing and importing the bindings were verified in the trial.
   The results of ``make check-swig-py`` were not verified.
   If ``configure`` or ``make swig-py`` fails, retain the complete error output and investigate the cause.

Also check compatibility of plugins and project-local extensions before upgrading.
If a plugin used in your business has its own migration procedure, install the required version before running ``upgrade``.
If you continue to use Apache mod_wsgi, check that mod_wsgi itself was built with the same Python as the virtual environment.
In this page's configuration, Apache only acts as a reverse proxy, while ``tracd`` running on uv's Python handles Trac.
OS-distributed mod_wsgi is linked against OS Python and therefore cannot be combined with uv's Python.

3. Stop writes and collect migration data
-----------------------------------------

First collect data for rehearsal. Stop writes to the old service while collecting the data.
Switch the web entry point to maintenance mode and stop every path that writes to the target environment: old Trac processes,
incoming mail, repository hooks, scheduled jobs, API integrations and so on.
**Capture the Trac database and Subversion repositories at the same point in time.** If one is newer than the other,
the repository cache and actual revisions will not match, leading to synchronization errors when displaying change history.

Run the following as the old environment's OS user, in the shell where the variables from step 1 are set.
The ``hotcopy`` destination must be a directory that does not yet exist and is outside the source Trac environment.
If a link is involved, also check that the actual destination is outside the original environment.
With MySQL/InnoDB, dumps may wait for locks held by ``hotcopy``, so append
``--no-database`` to the ``hotcopy`` command below to collect the files.
Collect the DB separately using the ``mysqldump`` example below,
and suspend all writes and schema changes until both operations are complete.


.. code-block:: sh

   umask 077
   backup_dir=$(mktemp -d "$HOME/trac-1.6-backup.XXXXXXXX")
   "$old_admin" "$old_env" hotcopy "$backup_dir/project"

For multiple projects, run ``hotcopy`` for each environment. Collect Subversion repositories at the same time.

.. code-block:: sh

   svnadmin hotcopy /path/to/repos/repo "$backup_dir/repo"
   svnadmin verify "$backup_dir/repo"

- For **SQLite**, if the DB is inside the environment, the copy normally includes the DB file.
  If ``[trac] database`` contains an absolute path or there is a symlink outside the environment,
  save the actual file separately while writes are stopped.
- **If the attachment storage location is a symlink**, even successful ``hotcopy`` on an older version
  does not necessarily include the actual attachment data. While all writes are stopped, also save the real attachment directory and
  restore it independently in the destination. Check the link target in the destination and do not start services,
  convert or recover attachments while sharing the actual production files.
- For **PostgreSQL / MySQL**, check the result of the Trac backup and secure the DB dump needed for restoration.
  Examples of separate dumps performed by the DB administrator are below. Prepare the client tools and connection settings.
- Save external htpasswd/htdigest files, shared configuration, inherited templates and plugins, repositories and hooks,
  and web server and systemd configuration separately. Check the targets of symlinks included in the copy.
  Configuration and backups contain credentials, so restrict access to operators at the transfer destination as well.
- If VM snapshots or equivalent allow reverting to the pre-operation state at any time, you may omit an additional backup at the destination.
  The data collected here is not a backup but a copy used to migrate data from the old environment to the destination.

Example collection and restoration with PostgreSQL. Replace the host and DB names and prepare an empty DB at the destination.
Configure roles and ownership at restoration so Trac has the permissions necessary for schema upgrades at the destination.

.. code-block:: sh

   pg_dump -h old-db -U trac -Fc -f "$backup_dir/project.pg.dump" trac_old
   pg_restore --exit-on-error --no-owner --no-privileges -h new-db -U trac \
       -d trac_new /path/to/project.pg.dump

Example collection and restoration with MySQL. Prepare an empty DB at the destination that inherits the original character set and collation.
Run each restore command after transferring the dump to a location readable at the destination.

.. code-block:: sh

   mysqldump -h old-db -u trac -p --single-transaction --skip-lock-tables trac_old > "$backup_dir/project.mysql.sql"
   mysql -h new-db -u trac -p trac_new < /path/to/project.mysql.sql

Check each command's exit status and output. For instructions corresponding to your DB version, see
`PostgreSQL pg_dump <https://www.postgresql.org/docs/current/app-pgdump.html>`__ or
`MySQL mysqldump <https://dev.mysql.com/doc/refman/8.4/en/mysqldump.html>`__.
The old service may be restarted once data collection for rehearsal is complete.
For production cutover, stop writes from the day's data collection until the decision to switch over is made.

4. Restore to a separate environment and upgrade Trac data
-----------------------------------------------------------

On the new host, transfer the collected data to a location readable by the ``trac`` user.
Create a rehearsal copy in a directory separate from production. In this example,
projects are placed under the parent environment directory ``/var/trac-rehearsal/projects``.
Multiple projects can be served together using ``tracd`` with ``-e``.

.. code-block:: sh

   # As root
   REH=/var/trac-rehearsal
   test ! -e "$REH" && echo "OK: not yet created" || echo "Already exists: abort"
   install -d -m 0755 "$REH/projects"
   cp -a /path/to/transferred-backup/projects/. "$REH/projects/"
   cp -a /path/to/transferred-backup/htpasswd "$REH/.htpasswd"
   chown -R trac:trac "$REH"
   chmod 640 "$REH/.htpasswd"

Check that the new ``trac`` user has the permissions required to read and write environment configuration, the DB, attachments and logs.
If the OS user differs, the OS administrator should adjust ownership and groups on the new environment.
Review ``conf/trac.ini``, inherited configuration and symlinks, then complete these steps before running the new ``trac-admin``.

- For SQLite, refer to the file in the copy. For a SQLite file brought in from outside the environment,
  you could place it at ``db/trac.db`` in the new environment and set ``database = sqlite:db/trac.db``.
- For PostgreSQL / MySQL, set the connection destination to the newly restored DB. Use separate DBs for rehearsal and production.
  Change the new environment's DB user permissions and connection controls so it cannot connect to the old production DB.
- Adapt ``[inherit]``, attachment storage, authentication files, repositories, and absolute paths to logs and static files for the new environment.
  Restore repositories separately and check the destinations of hooks and CI integrations.
  For Subversion, if repository paths and UUIDs match the old environment, Trac can reuse the caches it holds in the DB.
- **Disable plugins incompatible with the fork.** Move files in each environment's ``plugins/`` to a different location
  and remove lines enabling the plugins (``plugin-name.* = enabled``) from ``[components]`` in ``conf/trac.ini``.
  Leaving the files in place may cause errors at startup.

  .. code-block:: sh

     # As root; <project> is the environment name
     E="$REH/projects/<project>"
     sudo -u trac install -d "$E/plugins.disabled"
     sudo -u trac sh -c "mv $E/plugins/* $E/plugins.disabled/ 2>/dev/null; true"
     grep -n "<plugin-name>" "$E/conf/trac.ini"

- During rehearsal, restrict external access and set SMTP and notification plugin destinations to testing endpoints.
  Run integration jobs and hooks in a configuration that does not write to production systems.

Upgrade the restored environment. If ``upgrade`` fails, inspect its cause and logs, correct the problem, and start over from an unupgraded copy.
The new ``trac-admin`` determines the existing schema. If ``Database is up to date`` is displayed, that DB does not require upgrading.
**For multiple projects, run it for each environment**, because schema versions can differ between environments.

.. code-block:: sh

   # As the trac user
   cd ~/udi-custom-trac
   REH=/var/trac-rehearsal
   (
     set -e
     for p in project1 project2; do  # Replace with the actual project names
       echo "=== $p"
       uv run --no-project trac-admin "$REH/projects/$p" upgrade
       uv run --no-project trac-admin "$REH/projects/$p" wiki upgrade
       uv run --no-project trac-admin "$REH/projects/$p" permission list
       uv run --no-project trac-admin "$REH/projects/$p" repository list
     done
   )

- By default, ``upgrade`` backs up the DB to ``db/`` before upgrading.
  If you can revert using VM snapshots or equivalent, you can skip the backup with ``upgrade --no-backup``.
- ``wiki upgrade`` updates the bundled Wiki help. It checks that both
  ``MarkdownFormatting`` and ``MarkdownFormatting/ja``, which explain Markdown syntax, have content.
  If a bundled page would be missing or empty after upgrading, the command aborts before saving the Wiki pages.
  In the above procedure, the loop stops when a command fails. Any earlier ``upgrade`` is not undone.
  Check the affected project and distribution in use.
  Even if migration was completed with an older development release, upgrading the DB alone does not add the Wiki pages.
  Take a backup and run ``wiki upgrade`` for the affected project with the new version.
  This upgrades all bundled Wiki pages. The above two pages are preserved if their last editor is not ``trac``.
  Warnings are emitted for custom pages with empty content, while other pages continue to be upgraded.
  Check the pages named in the warnings and edit their content as necessary.
  Back up custom content in advance if its recorded editor is ``trac``, for example due to ``wiki import``.
  Bundled help added by ``wiki upgrade`` is read-only, just as in new environments.
  The existing pages' read-only settings do not change. Wiki administrators should make pages added
  during previous migrations or individually using ``wiki load`` below read-only as necessary.
- Use ``repository list`` to check that repository paths are appropriate for the new environment.
  For Subversion, also check that the value of ``svnlook youngest /path/to/repos/repo`` matches the latest revision
  recorded in Trac's DB. If the DB is newer, the collection times in step 3 did not match.
- If the web server directly served static files under ``/chrome/`` (the old environment's ``Alias``),
  remove that configuration for the fork. ``tracd`` serves them. If you want to serve them directly,
  generate them with ``uv run --no-project trac-admin "$REH/projects/<project>" deploy /path/to/new-deploy`` and switch the serving path.
- If the repository cache needs resynchronization, check the path and read permissions before running
  ``uv run --no-project trac-admin "$REH/projects/<project>" repository resync <repository-name>``.
  This can take time if there are many revisions.

Attachment storage in the migrated project
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The target is the existing ``[attachment]`` section in each project's ``conf/trac.ini``.
Available from trac moon 1.8.0 onward; this example shows the defaults.
Always run administrative commands for conversion, reverse conversion and recovery as the same OS user as the Trac service.
Storage directories are created so that only that user can access them.

.. code-block:: ini

   [attachment]
   compression_enabled = true
   compression_level = 1
   compression_ignore_extensions = .zst,.zstd,.zip,.gz,.gzip,.tgz,.bz2,.tbz,.tbz2,.xz,.txz,.tzst,.7z,.rar,.lz4,.lzma,.br,.z,.svgz,.jar,.war,.apk,.epub,.docx,.docm,.xlsx,.xlsm,.pptx,.pptm,.odt,.ods,.odp,.webp,.avif,.heic,.heif,.mp3,.aac,.m4a,.ogg,.opus,.flac,.mp4,.m4v,.mov,.webm,.mkv

Compression is enabled even when not explicitly configured. To keep new attachments and same-name replacements uncompressed, set ``compression_enabled = false``.
Disabling compression does not prevent reading already-compressed attachments. The level is an integer, not a compression percentage.
Be careful if custom plugins or similar directly open ``Attachment.path``, retrieve the physical file size,
or pass that path to an external web server. For compressed attachments, ``Attachment.path`` points to the internal compressed file.
Use ``Attachment.open()`` for the original content and ``Attachment.size`` for the original size; check compatibility before deployment.
Plugins and scripts that directly modify the ``attachment`` table via SQL or directly move or delete attachment files
cannot be used for compressed attachments. The correspondence may break, leaving attachments unreadable or causing compressed data to be served as-is.
Use ``Attachment.move()``, ``reparent_all()`` and ``delete()``.
The ``size`` passed to ``Attachment.insert()`` must match the number of bytes readable from the stream's current position.
If it does not match (including omission by passing ``None`` or ``0``), registration is refused regardless of whether compression is enabled.
You can disable compression for new attachments until compatibility is addressed (configuration alone does not revert already-compressed attachments to the old format).
Specify an integer between ``1`` and ``22`` supported by the zstd implementation in your runtime.
Normally use ``1``; measure storage time and memory usage before increasing it.
Specifying an exclusion list replaces the default list. It is a comma-separated list of case-insensitive suffix matches;
for example, ``.gz`` also matches ``archive.tar.GZ``. An explicitly empty value means no extension-based exclusions.
Excluded attachments retain their original content, and non-excluded attachments that do not shrink remain uncompressed.
PNG, JPEG and GIF are not excluded by default, because compression can reduce their size in cases such as screenshots.
Saving the configuration and restarting the service does not automatically convert past attachments or recompress them at the configured level.

Do not directly compress upstream Trac 1.6.x files. Use an environment with Python 3.14 or later that passed the zstd check above,
and target only the destination copy restored and upgraded in step 4.
If there are multiple environments, check each one's ``conf/trac.ini`` and DB connection destination.
Start with a single rehearsal environment where writes have stopped.

.. code-block:: sh

   admin=/home/trac/udi-custom-trac/.venv/bin/trac-admin
   env=/var/trac-rehearsal/projects/project1
   "$admin" "$env" attachment compress --dry-run

Follow `attachment configuration and migration of existing attachments <upgrade.html#attachment-migration>`__.
Verify the backup of the DB and files taken at the same point in time, the restoration test, space requirements and reasons for skips
before proceeding to ``--apply``.
If interrupted or an error occurs, retain the originals and recovery data, and follow `interruption and recovery during attachment conversion <upgrade.html#attachment-recovery>`__.
Because the commands do not automatically detect whether the normal service has stopped, the administrator must ensure all writes are stopped during conversion and recovery.
Do not delete unrecoverable records or unreferenced files by guesswork, and do not resume writes until content hashes, sizes and counts have been verified.
The production copy is captured again in step 6; if migrating attachments, repeat these checks on that copy.
For rollback, use the old source DB and files as a pair, as in step 7.

Adding only Markdown help to an environment migrated with an older development release
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Instead of upgrading all bundled Wiki pages, you may add only the missing pages.
Stop service writes and take a backup first. Use ``trac-admin`` and Python from the same virtual environment
in which the new wheel was installed in step 2.3.

.. code-block:: sh

   cd ~/udi-custom-trac
   TRAC_ENV=/path/to/migrated-project  # Replace with the actual migration destination
   ./.venv/bin/trac-admin "$TRAC_ENV" wiki list
   PAGES=$(./.venv/bin/python -I -c 'import trac.wiki; from pathlib import Path; print(Path(trac.wiki.__file__).parent / "default-pages")')

Run only the command for each page that is not listed. **Running a command for an existing page updates its content.**
``%2F`` in the filename corresponds to ``/`` in the page name.

.. code-block:: sh

   ./.venv/bin/trac-admin "$TRAC_ENV" wiki load "$PAGES/MarkdownFormatting"
   ./.venv/bin/trac-admin "$TRAC_ENV" wiki load "$PAGES/MarkdownFormatting%2Fja"

Check the links and page content in step 5.4.

Fixing default reports from older environments
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

When running ``upgrade`` on an old environment, you may see a message like the following
(shown here as emitted in the Japanese locale):

.. code-block:: text

   レポート 1, 2, 3, 4, 5, 7, 8 をアップグレードできなかったため
   "ambiguous column name" エラーが起きないように手動で変更する必要が
   あるかも知れません。

The message indicates that reports 1, 2, 3, 4, 5, 7 and 8 could not be upgraded and may need manual changes
to prevent an "ambiguous column name" error.

The ``description`` column was added to ticket enum values, making ``description`` in the default reports ambiguous.
The automatic fix only works if the reports have not been modified. If column names have been changed, for example for Japanese localization,
you must fix them manually (see "Description field added to ticket enums" in
`UPGRADE.rst <https://github.com/updateit-co-jp/editroom-tracmoon/blob/main/UPGRADE.rst>`__).

First, check how often ``description`` occurs in the affected reports and the alias of ``ticket`` (read-only).

.. code-block:: sh

   # As the trac user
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

If every report uses ``description`` exactly once and the alias of ``ticket`` is ``t``,
stop Trac and replace it with ``t.description`` as shown below.
An ``assert`` causes the procedure to stop without updating anything if any report has a count other than one.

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

After replacement, open the affected reports in the rehearsal environment and check that they do not produce errors.
User-created reports that include ``description`` and join with ``enum`` may also need similar changes.

.. note::

   In our trial, this message was observed in the ``upgrade`` output. The result of the replacement above was not verified.

5. Compare behavior in the rehearsal environment
------------------------------------------------

5.1 Run tracd continuously under systemd
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Adjust the unit from the `installation procedure <install.html#systemd-daemon-trac>`__ for multiple projects.
If the old environment used a prefix such as ``/trac``, use the same prefix with ``tracd --base-path``.
``-e`` specifies the parent directory of the environments, and the initial ``*`` in ``--basic-auth`` tells it to use the same authentication file for all projects.
``tracd`` only authenticates on access to ``/<project-name>/login``. Anonymous viewing remains available without authentication as before.

.. code-block:: sh

   # As root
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

- ``SupplementaryGroups=svn`` is the group used to read Subversion repositories. Adjust it for your environment.
- Set the **realm** (the last value in ``--basic-auth``) to the **same value** as the old environment's ``AuthName``.
- ``--no-python-downloads`` prevents downloads from the internet at startup and uses Python in ``UV_PYTHON_INSTALL_DIR``.
- The example above uses production paths. **During rehearsal, leave the unit itself unchanged and use a drop-in (override) to point to rehearsal data.**
  To switch to production, simply remove the drop-in to restore the production paths.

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

  The empty ``ExecStart=`` clears the original command so the next line replaces it.
  To roll back, run ``rm /etc/systemd/system/trac.service.d/rehearsal.conf && rmdir /etc/systemd/system/trac.service.d &&
  systemctl daemon-reload && systemctl restart trac.service``.

5.2 Configure Apache as a reverse proxy
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Choose a configuration from the `HTTPS guide <https.html>`__. This example first verifies only the proxy over HTTP.
Apache serves only as the entry point.

.. code-block:: sh

   # As root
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

Check that ``/trac`` redirects to ``/trac/``, and that the project top page returns HTTP 200.
The old Apache environment's ``Alias /trac/chrome/...``, ``mod_wsgi`` settings (``WSGIScriptAlias``),
and authentication via ``LocationMatch`` for ``/login`` are unnecessary with this configuration. Do not carry them over.
To serve over HTTPS, use the virtual host described in the `HTTPS guide <https.html>`__ and set
``base_url``, ``use_base_url_for_redirect`` and ``secure_cookies`` in ``[trac]`` in ``trac.ini`` (the trial in this guide used HTTP).

5.3 Verify authentication
~~~~~~~~~~~~~~~~~~~~~~~~~

If the old site uses external Apache authentication, include that authentication in your verification
so that the login name is the same in the new environment.

Keeping existing passwords
^^^^^^^^^^^^^^^^^^^^^^^^^^

Specify the htpasswd file copied to the destination in ``tracd --basic-auth``. ``$apr1$`` can still be verified.
Because authentication moves from Apache to ``tracd``, **DES crypt, SHA-256 and SHA-512 formats** are verified by ``passlib``.
Check that you installed ``passlib`` in step 2.3, and try logging in as every user with one of these formats
(in the trial we verified that ``tracd`` starts and login works with ``passlib`` installed;
we did not verify login by a user with a DES crypt password).
If a user cannot log in, re-register that user's password using bcrypt.
For users with ``{SHA}`` (unsalted SHA-1), always re-register their passwords using bcrypt.
Existing formats and bcrypt may coexist in the file. To create new users or change passwords, use Apache's
``htpasswd -B -C 10 /path/to/htpasswd username``; the password is stored in bcrypt ``$2y$`` format.
Keep bcrypt passwords within 72 bytes in UTF-8.
If Apache continues to handle authentication, point the destination's ``AuthUserFile`` to the copied file and verify login through Apache.
To retain Digest authentication, specify ``project name,path to htdigest,old realm`` in ``tracd --auth``.

Re-registering users instead of retaining passwords
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Use a new authentication file at the destination and set passwords different from the previous ones for continuing users.
Retain the old authentication file for rollback. If authentication is handled by LDAP, SSO or similar, select in that authentication system
which users may access the new environment. To revoke old passwords or sessions in the authentication system as well, do so in that system.

Example of creating a new htpasswd file for Basic authentication. Replace ``admin`` and ``user1`` with actual login names.
Use ``-c`` only for the first invocation. Before running it, check that the destination ``htpasswd-new`` does not exist.

.. code-block:: sh

   cd ~/udi-custom-trac
   (umask 077; htpasswd -cB -C 10 "$PWD/htpasswd-new" admin)
   htpasswd -B -C 10 "$PWD/htpasswd-new" user1

Point the service handling authentication (``tracd --basic-auth`` or Apache's ``AuthUserFile``) to the new file,
and adjust its owner and permissions so the service user can read it.
Restrict access to the destination to operators and, while Trac is stopped, execute the following SQL against the restored **destination DB**.
Check the connection destination in the client for your DB, commit the deletion, then start Trac.
For SQLite, open the destination DB file identified in step 4.
If there are multiple projects, perform the operation for each environment.
This invalidates all Trac login sessions carried over from the old environment, requiring users to log in again.

.. code-block:: sql

   DELETE FROM auth_cookie;

Migrated tickets and comments retain their original usernames. Re-registering a user with the same username applies the migrated permissions and group memberships.
Before making the site public, review directly granted permissions and group memberships using ``trac-admin`` with ``permission list``.
If using a new administrator name, run ``permission add <login-name> TRAC_ADMIN`` at the destination.
Check that administrators can log in with their new passwords, and that users not re-registered cannot authenticate with old passwords or old login cookies.

5.4 Post-migration checks
~~~~~~~~~~~~~~~~~~~~~~~~~

- Compare logging in and out, administering the site, and regular and anonymous users' read and write permissions against the post-migration operations policy.
  Also check anonymous viewing and verify that authentication occurs only on login.
- Check ticket numbers, comments and change history, custom fields, workflows and reports.
  Open reports fixed in step 4 and verify that they do not produce errors.
- Check that Japanese text is displayed correctly (character encoding settings such as ``[trac] default_charset`` are carried over from the old environment).
- Open Wiki history and attachments and old ticket attachments, and try creating and updating test tickets, Wiki pages and attachments.
- In the ticket comment field, check that ``WikiFormatting`` and ``MarkdownFormatting`` are listed as formatting help ("書式のヘルプ" in Japanese),
  and that the latter opens the Markdown guide. Links are displayed depending on the pages present, not on the selected format.
  If pages exist but links do not appear, check that the web service points to the same version and project as the upgrade destination.
- Check Git/Subversion browsing (``/browser``, ``/log``), changeset links, notifications, plugins and external integrations.
- Check that Trac and web server logs (``journalctl -u trac.service`` and Apache's error log) contain no errors,
  and rehearse reverting to the old configuration.

6. Switch production over
-------------------------

1. Announce the downtime and stop the old service and integration jobs (the web entry point, ``svnserve`` and so on).
   Repeat the data collection from step 3 now. Capture the Trac DB and repositories at the same time.
2. Perform step 4 on the day's copy and the new empty DB. Keep production and rehearsal environments separate
   to prevent tickets created during rehearsal or similar from appearing in production. Do not carry rehearsal data over.
   If re-registering users, also apply the authentication destination configuration and login session invalidation from step 5 to the production copy.
3. Start ``tracd`` with production paths. Remove the drop-in from step 5.1, run ``daemon-reload``, and restart ``trac.service``.
4. Switch the proxy forwarding destination and DNS. If the hostname or path changes, configure redirects and check that existing links open.
   During cutover, avoid allowing users to write to both the old and the new environment.
5. Have only operators check HTTPS, login, viewing, writing, attachments and logs. After verification, resume user access and production integrations.
6. Retain the old service, old projects, old DB and data captured immediately after shutdown for rollback.

7. Roll back if problems arise
------------------------------

Stop the new service and integration jobs and point the public URL back to the old service.
Start the old version with the old projects and old DB as a pair. If old data has been modified,
restore the pre-cutover projects and DB together.
Verify login, viewing tickets, downloading attachments and writing in the old environment, then resume integration jobs.

If users made updates in the new environment after cutover, also preserve the new projects and DB.
Check the changes and decide how to apply them to the old environment before resuming user writes.

For updates to the fork after migration, see the `upgrade procedure <upgrade.html>`__.
