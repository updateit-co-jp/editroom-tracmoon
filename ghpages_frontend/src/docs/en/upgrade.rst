Upgrade guide
=============

This guide describes how to update a Trac installation managed with uv using a distributed wheel.
To migrate from upstream Trac 1.6.x, see `Migrating from upstream Trac 1.6.x <migration-1.6.html>`__.
The following uses the configuration in the `Installation guide <install.html>`__ as an example. For other configurations,
substitute the actual service name and paths to the virtual environment, project, and wheel.

Checks before updating
----------------------

- Download the target wheel and release notes from `GitHub Releases <https://github.com/updateit-co-jp/editroom-tracmoon/releases>`__.
  Retain the previous wheel and dependencies in case you need to roll back.
- The ``pip`` instructions in `UPGRADE.rst (original English document) <https://github.com/updateit-co-jp/editroom-tracmoon/blob/main/UPGRADE.rst>`__
  are outside this fork's supported operating procedure. Use the ``uv pip`` and ``uv run --no-project`` commands in this guide.
- trac moon 1.8.0 and later require Python 3.14 or later with the standard ``compression.zstd`` module available. Python 3.13 virtual environments cannot be reused. This guide uses uv-managed Python 3.14.
  If also changing Python versions, prepare a Python 3.14 virtual environment in a separate working directory beforehand
  and install the new wheel and required dependencies.
- If you use plugins, database drivers, or Subversion Python bindings, check which versions work with the target Trac and Python.
  Test the upgrade and recovery in a verification environment restored from a production backup before proceeding.
- jQuery and jQuery UI are not bundled. Rewrite plugins and ``site_head.html`` that use ``jQuery`` or ``$`` with standard DOM functions or equivalents.
  See `RELEASE-1.8.rst (English) <https://github.com/updateit-co-jp/editroom-tracmoon/blob/v1.8.0.release/RELEASE-1.8.rst>`__ for details.
- If docutils is installed, upgrade it to 0.23.1 or later. Older versions have an XSS vulnerability involving
  reStructuredText image alternative text (CVE-2026-144966). Updating Trac without the ``rest`` option
  does not update an already installed docutils. After updating Trac, run
  ``uv pip install --python .venv/bin/python --upgrade "docutils>=0.23.1"``.
- If you use ``tracd`` Digest authentication and the reverse proxy removes the leading path segment of the public URL when forwarding,
  add ``--digest-public-url`` to the ``tracd`` startup arguments. Otherwise, login will fail after the update.
  For example, if ``https://trac.example.org/trac/login`` is forwarded to ``/login``,
  specify ``--digest-public-url=https://trac.example.org/trac``.

- Authentication with an external SMTP server requires ``[notification] use_tls = true``.
  Verify that the SMTP server supports STARTTLS.
- With ``use_tls = true``, the SMTP server certificate and hostname are verified regardless of whether authentication is used.
  Upstream Trac 1.6 does not perform this verification, so notifications that were previously delivered can now fail if a self-signed
  or internal CA certificate is not trusted or if the name in ``smtp_server`` differs from the certificate (for example, an IP address).
  Add the certificate or CA to the trust store used by Python (one option is to set the ``SSL_CERT_FILE`` environment variable for the Trac process),
  and configure ``smtp_server`` with the name listed in the certificate. Verify notification delivery during migration testing.
- Trac's own Basic authentication no longer accepts unsalted SHA-1 htpasswd entries in ``{SHA}`` format.
  Re-register affected users' passwords with bcrypt and install passlib and ``bcrypt<4.1.0``.
  When authentication is delegated to the web server, Trac's own verification is not used.
- ``[trac] max_urlencoded_body_size`` applies to the entire URL-encoded request body (default: 8388608 bytes, 8 MiB).
  For multipart requests, the same limit applies to the combined byte size of text fields that the parser spills from memory to temporary files.
  Text fields that remain in memory and attached files are not included in this sum.
  ``[trac] max_multipart_body_size`` limits the entire multipart body, including all fields, attachments, boundaries, and other overhead
  (default: 134217728 bytes, 128 MiB). Exceeding either limit returns HTTP 413.
  If allowing large attachments, also check the per-file ``[attachment] max_size`` and reverse proxy limits.

Stop the service and back up
----------------------------

Have the OS administrator stop the service and prevent user writes.

.. code-block::

   sudo systemctl stop trac.service

As the ``trac`` user, make a backup using the virtual environment from before the update.
For the ``hotcopy`` destination, specify a directory that does not yet exist, outside the original Trac environment.
Even if reached through a link, the actual destination must be outside the environment. On earlier versions, choosing a location inside the environment
may cause the output to be copied recursively while copying.

The following example uses ``hotcopy`` with the database included, as for SQLite. **For MySQL/InnoDB**,
the usual ``hotcopy`` dump may wait on locks held by hotcopy itself.
In the example below, put ``--no-database`` immediately after the ``hotcopy`` destination (before ``&&``) to capture only the files,
then, while all writes and schema changes remain stopped, separately save the database using
``mysqldump --single-transaction --skip-lock-tables``. A files-only copy or interrupted dump is insufficient for migration.
Follow the `backup and restore examples in the 1.6 migration guide <migration-1.6.html>`__, restore both into a separate environment, and check attachments.

.. code-block::

   cd ~/udi-custom-trac &&
   mkdir -p "$PWD/backups" &&
   backup_id=$(date +%Y%m%d-%H%M%S) &&
   uv run --no-project trac-admin "$PWD/project" hotcopy "$PWD/backups/project-$backup_id" &&
   uv pip freeze --python .venv/bin/python > "$PWD/backups/python-$backup_id.txt"

If the existing environment was created without uv, use the ``trac-admin`` from the currently used environment for the backup.
Save authentication files and configuration and data outside the project separately.
If using PostgreSQL or MySQL, also check the database restore procedure.
If any command fails, do not proceed with the update. Retain the partial copy and error output, identify the missing pieces,
and take another backup to a new destination.
With older versions prior to the update, even a successful ``hotcopy`` may not include an external attachment storage location.
Restore to an isolated environment that does not reference the production database or attachments.
Verify that both the database and attachments (including externally stored ones) are present and can be read with the same contents as the original before proceeding.

Install the new wheel and update the project
--------------------------------------------

If continuing to use the same Python version, install the target wheel into the service's ``.venv`` as the ``trac`` user.

.. code-block::

   uv pip install --python .venv/bin/python --upgrade "/path/to/trac-X.Y.Z-py3-none-any.whl[markdown]"

``[markdown]`` installs ``markdown-it-py``, which is required for Markdown editing of tickets, at the same time.
Even if the previous wheel was installed without ``[markdown]``, adding it during the update enables Markdown mode.
Markdown itself does not require changes to ``trac.ini``. New attachment storage uses compression by default, so also review the attachment settings below.
pytz, required for named regional time zones, is now a required dependency of the Trac wheel.
Even if pytz was not installed with the old version, the above update command installs it automatically.

If also switching Python versions, run subsequent commands in the new working directory prepared above
and update ``WorkingDirectory`` in ``trac.service`` to that directory.
Specify the actual absolute paths to the project and authentication file.
If the unit was edited, have the OS administrator run ``sudo systemctl daemon-reload`` before starting the service.

Check the virtual environment dependencies and the Trac version.

.. code-block::

   .venv/bin/python -I -c "from compression import zstd; assert zstd.decompress(zstd.compress(b'trac')) == b'trac'"
   uv pip check --python .venv/bin/python
   uv run --no-project tracd --version
   uv run --no-project python -c "from trac.util.datefmt import get_timezone; assert get_timezone('Asia/Tokyo') is not None"

If using named regional time zones, also check configuration and the display and storage of dates and times in the updated test environment.

When the displayed version matches the target version, update the project.
The following example runs from the original working directory.

.. code-block::

   uv run --no-project trac-admin "$PWD/project" upgrade

To update the bundled Wiki documentation, subsequently run
``uv run --no-project trac-admin "$PWD/project" wiki upgrade``.
The ``MarkdownFormatting`` page explaining Markdown syntax is added to existing projects by this command.
If ``upgrade`` fails, keep the service stopped and investigate the error.

If a MySQL update from v46 to v47 is interrupted, leave writes stopped and rerun ``upgrade`` using the same new version.
In MySQL, creation of the attachment metadata table and indexes is committed separately.
The upgrade resumes only if the metadata table is empty and its definition matches either the partially created or completed definition.
Resuming also requires permission to create a temporary validation table. If rows or definitions are unexpected,
do not manually change the table or version. Investigate the cause and, if needed, restore the pre-upgrade database and files as a matching set.

.. _attachment-migration:

Attachment settings and migration of existing attachments
---------------------------------------------------------

The settings belong in the existing ``[attachment]`` section of each project's ``conf/trac.ini``.
They are available in trac moon 1.8.0 and later. This example shows the defaults.
Always run the administration commands for conversion, reverse conversion, and recovery as the same OS user as the Trac service.
Storage directories are created so that only that user can access them.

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
PNG, JPEG, and GIF are not excluded by default because compression may reduce size for content such as screen captures.
If directories such as ``ticket`` or ``wiki`` within the attachments directory are symbolic links, new attachments beneath them are stored uncompressed
and conversion of existing attachments is reported as an error.
Changing the settings alone does not convert or recompress existing attachments.
Attachment payloads are stored as files; only metadata is stored in the database, including SQLite.
Downloads of compressed attachments do not use X-Sendfile. They validate the content and serve it from a decompressed temporary file.
Normally the temporary file is created in the attachment storage location. Only when this is impossible due to a read-only mount
or lack of write permission is Python's temporary directory used (for example, as configured by the service's ``TMPDIR``). Read permission for the original attachment is still required.
Ensure the temporary-file location has enough free space for the combined decompressed sizes of attachments read concurrently.
For read-only operation, designate a temporary directory dedicated to the service with adequate capacity.
Insufficient space or validation errors do not trigger switching to another storage location.
On Linux, before switching storage formats, the owner, group, mode, POSIX ACLs visible to the service, and extended attributes are compared.
ACLs and attributes in the user namespace are copied. If other attributes do not match, conversion stops rather than copying them by guesswork.
For new attachments, if equivalent permissions and attributes cannot be set on the compressed side, the upload is not rejected; it is stored uncompressed.
The same applies to same-name replacement. If the service has insufficient permissions to preserve the owner or non-user attributes,
these take the same values as for a new file.
When replacement of an uncompressed file with another uncompressed file fails, a copy that has altered permissions relative to the old file is not restored.
If neither a hard link nor a copy preserving permissions can be created, the filenames are exchanged atomically if supported by the file system;
otherwise, replacement is aborted without changing the original file.
If the outcome of the exchange is unknown, ``original`` in the recovery directory is a copy of the original content.
The original file identified by ``exchange_original`` in ``metadata.json`` is in ``new`` at the recovery destination after the exchange,
or at the original path before the exchange. Do not overwrite it if the database already reflects the replacement.
This check does not guarantee preservation of attributes accessible only with elevated privileges or native ACLs on macOS and Windows.
Disable compression in environments that depend on them, and do not migrate until after verifying permissions on a copy on the actual file system after compression and reverse conversion.

If you continue to use existing attachments as-is, the following conversion is unnecessary.
The attachment records remain the same. Administrators explicitly perform this conversion when they want to compress only the stored files to reduce server disk usage.

1. Use the same versions of Python and Trac as the target environment. Restore a matching point-in-time database and files backup
   to a copy isolated from production, and verify that the contents can be read. Try the procedure on that copy first.
   Stop existing production web/WSGI services, integration jobs, and all CLI commands that modify attachments while performing the conversion.
   Administration commands exclude concurrent conversion commands but cannot detect whether ordinary services have been stopped.
   The administrator must verify that all write paths have stopped.
2. Select one target, keep writes stopped, and use the administration command from the new version. Substitute the actual paths in the example below.

   .. code-block:: sh

      admin=/home/trac/udi-custom-trac/.venv/bin/trac-admin
      env=/absolute/path/to/project
      "$admin" "$env" help attachment compress
      "$admin" "$env" attachment compress --dry-run

   Do not continue with a version in which the command is unavailable. Review the number of target attachments, logical size,
   current stored size, reasons for skipping, estimated workspace, and active compression settings. A dry run counts compressed output size
   without writing it to the storage destination to estimate savings in attachment payload size (``estimated_payload_savings``), but does not measure actual filesystem allocation or changes in database size.
   Attachments that are not expected to reduce usage in terms of filesystem allocation units (normally 4 KB) are skipped as ``no size reduction``.
   Extended attributes and preallocation may cause discrepancies between estimates and measurements. Apply determines the outcome based on allocation size
   after preserving attributes (on systems where allocation size can be obtained).
   The resulting ``measured_payload_savings`` is the actual difference in attachment payload bytes, not the total difference in database,
   metadata, or filesystem usage. Allow additional space for recovery originals, temporary files, and backups.
   If using separate volumes, check free space on the ``.zstd-storage`` side when compressing
   and on the original attachment directory side when decompressing.
3. After checking the results and the backup, convert using the same target and settings.

   .. code-block:: sh

      "$admin" "$env" attachment compress --apply
      "$admin" "$env" attachment compress --dry-run

   To test incrementally, run with an option such as ``--limit 10``. Dry-run processes until the candidate count reaches the limit, while apply
   processes until the count of successful conversions reaches the limit, so the range of processed attachments may differ.
   Rerunning checks attachments from the beginning; the limit does not constrain the number of files read or execution time.
   When output is saved to a file, attachment name characters not representable in that character encoding are recorded using backslash escape codes.
   Actual filenames do not change.
   Review the success count and errors, and check that verified attachments have not returned to an unprocessed state.
   Migration compares SHA-256 hashes and logical sizes of the original and fully decompressed contents.
   This establishes equivalence to the actual file immediately before migration, not correctness going back to the original upload.
   As an extra check, export representative attachments through the CLI and compare them to the contents and sizes obtained before migration.
   Attachments found to have size mismatches or missing originals during pre-conversion checks are left unchanged and reported as ``ERROR``;
   conversion of the remaining attachments continues. If the conversion itself fails, for example because of insufficient disk space,
   write failure, or verification failure, it stops at that attachment.
   In both cases the command exits with a nonzero exit code. If an error occurs, keep the service stopped and preserve logs and recovery files.
   Do not resume conversion until you confirm that no errors or unresolved recovery records remain; see the recovery instructions below.
4. To restore already converted attachments to their old storage format, first verify the backup and stop writes before running:

   .. code-block:: sh

      "$admin" "$env" attachment decompress --dry-run
      "$admin" "$env" attachment decompress --apply

   If an old-format file remains at the original path, processing stops rather than overwriting it. Resolve outstanding recovery records.
   Filename length errors may occur when a long extension makes the old-format storage name exceed filesystem limits.
   For attachments registered using an earlier development version, process outstanding recovery records, then use the administration command to rename
   the attachment with a shorter extension before reverse conversion.
   Even after disabling compression for new storage, POSIX filesystems where hard links cannot be created may not support online replacement
   of a compressed attachment by a same-name uncompressed one. Stop writes and restore it to uncompressed form with ``decompress`` before replacement.

   ``compression_enabled = false`` is not a restore procedure. To return to the old Trac and Python versions,
   restore the old virtual environment and the pre-update database (with its old schema) and files as a matching set.
   If data was added or modified after the update, save that set separately before rolling back and decide how to handle the differences.

.. _attachment-recovery:

Interrupted attachment conversion and recovery
----------------------------------------------

When switching attachment storage fails, the old and new stored files and recovery records may remain.
Attachment conversion aborts when unresolved recovery records exist, requesting recovery first.
The administrator must stop all writes, take a separate backup of the current database and files, and preserve it along with the logs.
Specify the correct target environment when using the recovery command as well.

If attachments are being processed, ``hotcopy`` waits a few seconds before copying. If recovery records still remain,
it displays a warning and includes the recovery records and associated files in the copy.
The SQLite write lock is released during this wait and held while copying files and the database.
``attachment recover`` can also verify file content and run against a restored copy.
Paths in recovery records support both Windows and POSIX separators. Do not rewrite separators or delete recovery records during restoration.

``hotcopy`` copies symbolic links as links. If an attachment link points outside the restore destination
(including absolute links pointing to the source), it copies the remaining data, including the database, lists the affected links,
and returns a nonzero exit code. Attachments reached through those links are not included in the copy.
If recovery records cannot be inspected or some attachments cannot be copied, it also displays an error and attempts the specified database backup.
The exit code is nonzero; the copy alone cannot be judged sufficient for restoration.
Windows directory junctions are copied as the actual files at their destinations.
Only junctions that point back to the environment itself or the copy destination are excluded, listed, and result in a nonzero exit code.
If there is another junction to SQLite's database directory, the active database and WAL are not copied beneath it.
During a SQLite hotcopy including the database, the copied environment is not started; instead, the copied database configuration, including inherited settings, is inspected.
If it cannot be confirmed that the copy points to its snapshot via an environment-relative path (for example because of absolute paths, another database, or unreadable settings),
the snapshot is saved, its location is displayed, and the command exits nonzero.
Before opening the copy, edit ``[trac] database`` in its copy-specific configuration file to use an environment-relative path to the snapshot
while preserving URI options. If configuration points to a link to the source or a shared inherited configuration, first make the copy's configuration independent.
Do not edit the original settings; check the database and attachments in isolation.
If the usual PostgreSQL/MySQL dump destination points outside the copy, or if the dump file itself is a link,
the SQL dump is saved in a new dedicated directory within the copy. Its path is displayed and a nonzero exit code returned.
Restore the database from the displayed file, not from the original link destination.
On POSIX systems, PostgreSQL/MySQL dumps are saved with a mode allowing only the owner to read and write (0600).

When restoring PostgreSQL 17's default schema ``public``, the ``public`` schema already present in the new database
may conflict with the dump's ``CREATE SCHEMA public;``, stopping restoration with ``ON_ERROR_STOP=1``.
Preserve the original dump. In an isolated empty restore target, verify that the existing ``public`` schema is empty as expected.
If this conflict alone is the cause, change only the relevant schema creation statement to ``CREATE SCHEMA IF NOT EXISTS public;``
in a working copy of the dump, and try again with a new restore target.
Do not ignore other SQL errors.

For a complete backup, stop all writes and save the database, environment directory, and actual attachment directory as a matching set.
Include hidden files and recovery records.
For restoration, extract the attachments to a location separate from production, redirect links to the restored location, and only then open the environment.
Do not run ``attachment recover --apply`` while sharing actual files with production.
Non-cyclic relative links contained within the environment and links that open the entire environment under another name are supported.
Do not redirect links during backup.

.. code-block:: sh

   "$admin" "$env" attachment recover --dry-run

Only records that can be verified against the old and new metadata held in the database, the file SHA-256, and file identity can be recovered.
Check the dry-run results before performing any needed recovery.

.. code-block:: sh

   "$admin" "$env" attachment recover --apply
   "$admin" "$env" attachment recover --dry-run

Resume conversion or normal operation only after confirming that there are no errors and attachment contents and counts are correct.
Records whose state cannot be established are retained, and the command exits with a nonzero exit code.
Stored files and temporary files not referenced by the database are reported rather than deleted automatically.
If processing stopped before creation of a recovery record, work and recovery data such as ``.zstd-reverse-*``
or earlier ``.replace-*`` files may remain in the attachment directory. Preserve these and compare them against the database.
Even if the exit code is zero, investigate reported unreferenced files and determine whether recovery is necessary.
Normal addition of attachments to an existing ticket, for example, completes copying, compression, decompression and verification in temporary files before writing to the database.
``.trac-upload-*`` files left behind by a forced stop during preparation are unpublished temporary data; inspect them with ``attachment recover --dry-run``.
For both new attachments and replacements, the candidate is prepared before acquiring the SQLite write lock.
``hotcopy`` does not copy unpublished candidates, so the contents of replacements rejected due to conflicts are not included in the backup.
New compressed attachments reserve a name in the database without creating an uncompressed copy at the traditional storage location.
For additions or replacements involving compression formats, the new content remains in temporary storage until the recovery record is written.
Recovery records and files needed for recovery are included in copies.
If the caller has already started writing, as when creating a new ticket together with attachments,
the transaction is not released partway through because the ticket and attachments must be committed together.
Do not delete, rename, or overwrite files based on guesses.
If recovery is impossible, keep writes stopped and consider restoring from a matching point-in-time backup of the database and files.

Restart and check
-----------------

Have the OS administrator start the service and check its status and logs.

.. code-block::

   sudo systemctl start trac.service
   sudo systemctl status trac.service
   sudo journalctl -u trac.service -n 50

At the public URL, check login, ticket viewing and creation, attachments, Japanese display, and the plugins in use.
If recovery is necessary, stop the service and restore the old version's runtime environment and the pre-update project and database
as a matching set before starting it again.

For version-specific migration tasks, also see the
`original upgrade document (English) <https://github.com/updateit-co-jp/editroom-tracmoon/blob/main/UPGRADE.rst>`__.
