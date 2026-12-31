Installation guide
==================

This guide explains how to install Trac from a distributed wheel on a new Ubuntu virtual machine.
The example uses SQLite, a single Trac project, and systemd.
To migrate an upstream Trac 1.6.x environment, see `Migrating from upstream Trac 1.6.x <migration-1.6.html>`__;
to update this fork, see the `Upgrade guide <upgrade.html>`__.

In this standard configuration, search is restricted to signed-in users and MCP remains disabled by default.
If needed, see the `MCP operations guide <mcp.html>`__ or the
`Anonymous search operations guide <public-search.html>`__ after installation.

Requirements and preparation
----------------------------

- trac moon 1.8.0 and later require Python 3.14 or later with the standard ``compression.zstd`` module available. This guide uses uv to install Python 3.14.
  Even when the system Python is 3.12 or earlier, as on Ubuntu 24.04, you can leave the OS Python unchanged.
- Prepare a service OS user named ``trac`` with the home directory ``/home/trac``.
  Run uv installation, wheel installation, and Trac administration commands as this user.
  The OS administrator configures systemd and the reverse proxy.
- Obtain the appropriate wheel from `GitHub Releases <https://github.com/updateit-co-jp/editroom-tracmoon/releases>`__ and place it somewhere readable by the ``trac`` user.
  Dated development build filenames contain ``.devYYYYMMDD``.

.. _uv-wheel:

Install uv and the wheel
------------------------

Install uv as the ``trac`` user by following the `official uv instructions <https://docs.astral.sh/uv/getting-started/installation/>`__,
and verify it with ``uv --version``. Run the following steps as that user.
Replace the wheel path with the actual download location and filename.

.. code-block::

   mkdir -p ~/udi-custom-trac
   cd ~/udi-custom-trac
   uv python install 3.14
   uv venv --no-project --python 3.14 --managed-python .venv
   .venv/bin/python -I -c "from compression import zstd; assert zstd.decompress(zstd.compress(b'trac')) == b'trac'"
   uv pip install --python .venv/bin/python "/path/to/trac-X.Y.Z-py3-none-any.whl[markdown]" Babel
   uv run --no-project python --version
   uv run --no-project tracd --version

Keep the runtime ``.venv`` in this directory. Run subsequent ``uv run --no-project`` commands from here,
without another virtual environment activated, to use the ``.venv`` in which the wheel was installed.
If the zstd check above fails, stop installation and recreate the virtual environment with a Python build that supports libzstd.
The Python version number alone does not establish whether this optional module is available.
Babel is required for displaying Trac in Japanese.
pytz, which is required for named regional time zones (such as ``Asia/Tokyo``), is automatically installed as a required dependency of the Trac wheel.
The ``[markdown]`` option on the wheel path enables editing ticket descriptions and comments in Markdown
and installs ``markdown-it-py`` in the same virtual environment.
Markdown needs no ``trac.ini`` configuration; the mode becomes available when ``markdown-it-py`` is present.
If you use only the Trac Wiki format, you can omit ``[markdown]``.
If you use PostgreSQL or MySQL, install the corresponding Python driver in the same virtual environment.

Install on a VM without network access
--------------------------------------

Instead of the online procedure, prepare uv, Python itself, and a complete set of wheels including dependencies
on a machine with the same Ubuntu version and CPU architecture as the VM. Both machines use the same
Python 3.14 in this example, with support for SQLite, Markdown, Japanese display, and the authentication file described below.
Prepare OS dependencies separately (such as ``apache2-utils`` if creating an authentication file).

.. note::

   An ordinary wheel contains only Trac itself; dependencies are downloaded during installation.
   The release also has a bundle, ``trac-bundle-<version>-linux-cp314.zip``, containing dependencies pinned exactly
   to the versions in ``uv.lock``. Once Python 3.14 and uv are available,
   ``uv pip install --offline --no-cache --no-index --find-links ./wheels`` installs the same dependency versions in any supported environment.
   The target is standard CPython 3.14 on Linux: x86_64 with glibc 2.17 or later, and aarch64 with glibc 2.28 or later.
   Python itself and uv are not included. Instructions are in the ``README.txt`` contained in the ZIP.

   When using the bundle, you can skip ``pip download`` in the preparation steps on the connected machine below.
   You still need to bring ``uv`` and Python itself.

On the **connected machine**, install uv and specify the Trac wheel you have obtained.
Run the following when ``~/offline`` does not yet exist. Create a preparation virtual environment containing pip
with `uv venv --seed <https://docs.astral.sh/uv/reference/cli/#uv-venv>`__,
and collect wheels with `pip download <https://pip.pypa.io/en/stable/cli/pip_download/>`__.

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

If you use additional database drivers or plugins, include them in both ``pip download`` during preparation and
``uv pip install`` on the VM. Missing compatible wheels cause an error during preparation.
Transfer the entire ``~/offline`` directory, not the virtual environment.
Copy it to the VM's ``trac`` user's home directory, preserving execute permissions and symbolic links.

On the **VM**, replace the wheel filename with the actual name and install into a new virtual environment.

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

This shell disables uv network access and automatic Python downloads.
Do not move or delete ``~/offline/bin`` or ``~/offline/python`` after installation.
For systemd's ``ExecStart``, specify the path to the transferred uv (for example, ``/home/trac/offline/bin/uv``).

Create a Trac project
---------------------

This example creates project data in ``~/udi-custom-trac/project``.

.. code-block::

   uv run --no-project trac-admin "$PWD/project" initenv "Development project" "sqlite:db/trac.db"
   uv run --no-project trac-admin "$PWD/project" permission add admin TRAC_ADMIN
   uv run --no-project trac-admin "$PWD/project" permission add authenticated SEARCH_VIEW
   uv run --no-project trac-admin "$PWD/project" permission remove anonymous SEARCH_VIEW

A new project's initial permissions allow anonymous search. This example preserves search for signed-in users while removing
only the search permission granted to users who have not signed in. This is separate from permissions to view Wiki pages, tickets, and so on.

To use Japanese as the default display language, set ``default_language = ja`` in the ``[trac]`` section of ``project/conf/trac.ini``.

``admin`` is the Trac login name created in the next step. To use an authentication file,
the OS administrator installs Ubuntu's ``apache2-utils`` and the ``trac`` user runs the following.
The offline procedure has already installed ``passlib`` and ``bcrypt``, so the first ``uv pip install`` line is unnecessary in that case.

.. code-block::

   uv pip install --python .venv/bin/python passlib 'bcrypt<4.1.0'
   (umask 077; htpasswd -cB -C 10 "$PWD/htpasswd" admin)

Specify ``-c`` only when creating the authentication file for the first time. To add users to an existing file,
use ``htpasswd -B -C 10``. Verify administrator login and anonymous permissions before making the service public.

Use the following command to check that Markdown mode is available.
If it exits without error, ``markdown-it-py`` is installed.

.. code-block:: sh

   uv run --no-project python -c "import markdown_it"

You can first start ``tracd`` within the VM to check its response. Run the following command.
After checking ``http://127.0.0.1:8000/`` from another terminal, stop it with Ctrl+C.

.. code-block:: sh

   uv run --no-project tracd --hostname 127.0.0.1 --port 8000 --single-env "$PWD/project"

.. _attachment-storage:

Attachment storage settings
---------------------------

The settings belong in the existing ``[attachment]`` section of each project's ``conf/trac.ini``.
They are available in trac moon 1.8.0 and later. This example shows the defaults.

.. code-block:: ini

   [attachment]
   compression_enabled = true
   compression_level = 1
   compression_ignore_extensions = .zst,.zstd,.zip,.gz,.gzip,.tgz,.bz2,.tbz,.tbz2,.xz,.txz,.tzst,.7z,.rar,.lz4,.lzma,.br,.z,.svgz,.jar,.war,.apk,.epub,.docx,.docm,.xlsx,.xlsm,.pptx,.pptm,.odt,.ods,.odp,.webp,.avif,.heic,.heif,.mp3,.aac,.m4a,.ogg,.opus,.flac,.mp4,.m4v,.mov,.webm,.mkv

Compression is enabled even if not explicitly configured. To store new attachments and same-name replacements without compression, set ``compression_enabled = false``.
Compressed attachments remain readable after disabling compression. The compression level is an integer, not a percentage.
Take care if custom plugins or other integrations open ``Attachment.path`` directly, obtain the physical file size,
or pass that path to an external web server. For a compressed attachment, ``Attachment.path`` points to the internal compressed file.
Use ``Attachment.open()`` for original content and ``Attachment.size`` for original size,
and check compatibility before upgrading.
Plugins or scripts that directly modify the ``attachment`` table through SQL, or directly move or delete attachment files,
cannot be used with compressed attachments. They may break the association, preventing access to the attachment or serving it in compressed form.
Use ``Attachment.move()``, ``reparent_all()``, and ``delete()``.
The ``size`` passed to ``Attachment.insert()`` must match the number of bytes readable from the current position of the stream.
If they differ (including omission via ``None`` or ``0``), registration is rejected regardless of whether compression is enabled.
You can disable new compression until the integrations are compatible (the configuration alone does not restore compressed attachments to the old format).
Specify an integer from ``1`` to ``22`` supported by zstd in the runtime environment.
Normally use ``1``; measure storage time and memory before increasing it.
Setting an exclusion list replaces the default list. Matching is comma-separated, case-insensitive, and based on filename suffix;
for example, ``.gz`` also matches ``archive.tar.GZ``. An explicitly empty value means no extension-based exclusions.
Excluded attachments are stored in their original form; non-excluded attachments also remain uncompressed if compression does not reduce size.
Changing the settings alone does not convert or recompress existing attachments.
Attachment payloads are stored as files; only metadata is stored in the database, including SQLite.
Downloads of compressed attachments do not use X-Sendfile. They validate the content and serve it from a decompressed temporary file.
Normally the temporary file is created in the attachment storage location. Only when this is impossible due to a read-only mount
or lack of write permission is Python's temporary directory used (for example, as configured by the service's ``TMPDIR``). Read permission for the original attachment is still required.
Ensure the temporary-file location has enough free space for the combined decompressed sizes of attachments read concurrently.
For read-only operation, designate a temporary directory dedicated to the service with adequate capacity.
Insufficient space or validation errors do not trigger switching to another storage location.
On POSIX file systems that do not support hard links, online replacement of a compressed attachment by an uncompressed attachment may be impossible.
In that case, stop the service and first convert it to uncompressed form according to the `existing attachment migration procedure <upgrade.html#attachment-migration>`__.

Use Markdown mode
-----------------

With ``markdown-it-py`` installed, buttons to switch between "Trac Wiki" and "Markdown" appear above the edit fields for ticket descriptions and comments.
Regardless of which mode you use, Trac stores content in Trac Wiki format.
Without ``markdown-it-py``, the buttons are not displayed and Markdown editing is unavailable.
To enable it later, run the following as the ``trac`` user, then have the OS administrator restart the service with ``sudo systemctl restart trac.service``.

.. code-block:: sh

   uv pip install --python .venv/bin/python "markdown-it-py>=3.0"

Syntax and conversion limitations are documented on the project's Wiki page ``MarkdownFormatting/ja`` (Japanese).
Projects created using these steps include this page from the beginning.

.. _systemd-daemon-trac:

Manage Trac with a systemd daemon
---------------------------------

uv, Python, and the virtual environment are in the ``trac`` user's home directory.
Specifying ``User=trac`` and ``WorkingDirectory`` in the systemd system service runs Trac in that user's virtual environment,
and lets the OS administrator start, stop, or restart it with ``sudo systemctl`` without switching to the ``trac`` user.

The OS administrator creates ``/etc/systemd/system/trac.service``.
Adjust the uv path in ``ExecStart`` to match the output of ``command -v uv`` run as the ``trac`` user.
The initial ``project`` in ``--basic-auth`` is the name of the Trac data directory.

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

Load the unit, start it now, and enable it to start automatically when the OS boots.

.. code-block::

   sudo systemctl daemon-reload
   sudo systemctl enable --now trac.service

Use the following commands for everyday operation.

.. code-block:: sh

   sudo systemctl start trac.service     # Start
   sudo systemctl stop trac.service      # Stop
   sudo systemctl restart trac.service   # Restart
   sudo systemctl status trac.service
   sudo journalctl -u trac.service -n 50

After editing ``trac.service``, restart it after running ``sudo systemctl daemon-reload``.
To apply changes to ``trac.ini``, run ``sudo systemctl restart trac.service``.

Publish over HTTPS
------------------

The `HTTPS guide <https.html>`__ describes both deployment behind Apache2 and deployment using only ``tracd``.

Develop and build from source
-----------------------------

See the `repository README (Japanese) <https://github.com/updateit-co-jp/editroom-tracmoon/blob/main/README.rst>`__.
