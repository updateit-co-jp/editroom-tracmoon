# -*- coding: utf-8 -*-
#
# Copyright (c) 2026 update it, Inc. All rights reserved.
# Licensed under the Modified BSD License (see COPYING).

"""Explicit, offline attachment storage conversion and reconciliation."""
from contextlib import contextmanager, nullcontext
import errno
import os
import shutil
import sys
from tempfile import mkstemp

from trac.admin import AdminCommandError
from trac.attachment_storage import (
    AttachmentCompression, StorageTransition, UPLOAD_PREFIX, compress_candidate,
    decode, estimate_compressed_size, pending_journals, plain_hash,
    preserve_stat, reconcile,
    remove_owned, row_state, set_record, skip_reason, stat_identity,
    storage_dir, storage_path_exists)
from trac.core import TracError
from trac.util.text import printfout, stream_encoding


def _progress(message):
    # A maintenance log can use a legacy encoding (e.g. redirected stdout
    # on Windows). An unrepresentable name must not interrupt a batch after
    # its first conversion has already committed. Escape only in the report;
    # keys and payloads are never rewritten.
    encoding = stream_encoding(sys.stdout)
    printfout(message.encode(encoding, 'backslashreplace').decode(encoding))


def _arguments(args, allow_limit=True):
    mode = None
    limit = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ('--dry-run', '--apply') and mode is None:
            mode = arg
        elif arg == '--limit' and allow_limit and limit is None:
            i += 1
            try:
                limit = int(args[i])
                if limit <= 0:
                    raise ValueError()
            except (IndexError, ValueError) as exc:
                raise AdminCommandError("--limit requires a positive integer") \
                    from exc
        else:
            raise AdminCommandError("Unexpected argument: %r" % arg)
        i += 1
    if mode is None:
        raise AdminCommandError("Specify --dry-run or --apply; --apply "
                                "requires all environment writers stopped.")
    return mode == '--apply', limit


def _lock_error(exc):
    # Don't send the administrator looking for another process if the file
    # system can't lock files, e.g. NFS without its lock service.
    if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EDEADLK):
        return AdminCommandError("Another attachment migration is running")
    return AdminCommandError("Cannot lock the attachment storage directory: "
                             "%s" % (exc.strerror or exc))


@contextmanager
def _maintenance_lock(env):
    """Exclude concurrent conversion commands, with OS-released crash lock.

    All normal Trac services/writers must be stopped by the operator.
    A DB row lock plus identity checks additionally guard each switch.
    """
    directory = storage_dir(env, create=True)
    path = os.path.join(directory, '.migration-lock')
    flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)
    with os.fdopen(os.open(path, flags, 0o600), 'r+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise _lock_error(exc) from exc
        else:
            import fcntl
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise _lock_error(exc) from exc
        yield


def _temporary_bytes(size, reverse):
    # Compression can grow incompressible content; reserve a conservative
    # upper allowance for frame overhead, or enough for the uncompressed copy.
    return size + (0 if reverse else size // 128) + 1024 * 1024


def _available_bytes(directory):
    # A compressed-only move need not have created its legacy directory.
    # Check the nearest existing ancestor, on the volume which will receive
    # the staged bytes. Bind mounts can differ from the attachment root.
    while True:
        try:
            return shutil.disk_usage(directory).free
        except FileNotFoundError:
            parent = os.path.dirname(directory)
            if parent == directory:
                raise
            directory = parent


def _plain_candidate(attachment):
    """Stage verified plain bytes; do not publish the legacy path yet."""
    path = attachment.legacy_path
    parent = os.path.dirname(path)
    if os.path.normcase(os.path.realpath(parent)) != \
            os.path.normcase(os.path.abspath(parent)):
        raise TracError("Legacy attachment directory is redirected")
    os.makedirs(parent, exist_ok=True)
    if os.path.lexists(path):
        raise TracError("Legacy attachment path exists; reconcile recovery "
                        "files before reverse conversion")
    fd, stage = mkstemp(prefix='.zstd-reverse-', dir=parent)
    try:
        with os.fdopen(fd, 'wb') as output:
            decode(attachment.env, attachment._stored, attachment.size,
                   output)
            output.flush()
            preserve_stat(attachment.path, stage, os.lstat(attachment.path))
            os.fsync(output.fileno())
        if plain_hash(stage, attachment.size) != attachment._stored.sha256:
            raise TracError("Reverse conversion checksum mismatch")
        return stage, stat_identity(stage)
    except BaseException:
        os.unlink(stage)
        raise


def _switch(attachment, record, new_path, new_identity, old_identity,
            pending_new=None):
    env, key = attachment.env, attachment.storage_key
    before = attachment._storage_state()
    after = [*before[:2],
             *(record.values() if record else (None,) * 3)]
    change = None
    try:
        with env.db_transaction as db:
            # A migration is always an outer transaction, never an operation
            # inside a caller's pending metadata update.
            db("""UPDATE attachment SET time=time
                  WHERE type=%s AND id=%s AND filename=%s""", key)
            if row_state(env, key) != before or \
                    stat_identity(attachment.path) != old_identity:
                raise TracError("Attachment changed during migration")
            change = StorageTransition(env, key, before, after,
                                       attachment.path, new_path,
                                       pending_new=pending_new)
            db.on_completion(change.finish, after_rollback=True)
            # A migration must keep logical bytes identical.
            if change.payload['old_digest'] != change.payload['new_digest']:
                raise TracError("Attachment migration checksum mismatch")
            if pending_new:
                change.publish_pending(offline=True)
            set_record(db, key, record)
        if os.path.exists(change.journal):
            raise TracError("Attachment storage transition requires recovery; "
                            "both representations retained")
    except BaseException:
        if change is None:
            remove_owned(pending_new or new_path, new_identity)
        raise


def convert(env, reverse, args):
    from trac.attachment import Attachment
    policy = AttachmentCompression(env).policy()
    apply, limit = _arguments(args)
    direction = 'decompress' if reverse else 'compress'
    _progress("%s: %s; compression=%s level=%d; "
              "all writers must be stopped for --apply" %
              ('APPLY' if apply else 'DRY RUN', direction, policy[0], policy[1]))
    total = eligible = changed = skipped = errors = logical = physical = 0
    peak = savings = estimated_savings = 0
    with _maintenance_lock(env) if apply else nullcontext():
        if pending_journals(env):
            raise AdminCommandError("Attachment storage recovery is pending; "
                                    "run attachment recover --dry-run first")
        keys = env.db_query("SELECT type,id,filename FROM attachment "
                            "ORDER BY type,id,filename")
        for key in keys:
            total += 1
            converting = False
            try:
                a = Attachment(env, *key)
                if not a._is_valid_path(a.path) or \
                        os.path.normcase(os.path.realpath(a.path)) != \
                        os.path.normcase(os.path.abspath(a.path)):
                    raise TracError("Attachment path is redirected or outside "
                                    "the attachments directory")
                old_id = stat_identity(a.path)
                if old_id is None:
                    raise TracError("Attachment file is missing")
                logical += a.size
                physical += old_id[2]
                if a._stored is not None:
                    if reverse and storage_path_exists(a.legacy_path):
                        raise TracError("Legacy attachment path exists; "
                                        "reconcile before reverse conversion")
                    decode(env, a._stored, a.size)
                    reason = None if reverse else 'already compressed'
                else:
                    # Even a skipped legacy payload is checked for a
                    # recorded-size mismatch before being reported as safe.
                    plain_hash(a.path, a.size)
                    reason = 'already plain' if reverse else \
                             skip_reason(policy, a.filename, a.size)
                if reason:
                    skipped += 1
                    _progress("SKIP %r: %s" % (key, reason))
                    continue
                estimate = a.size
                if not apply and not reverse:
                    estimate = estimate_compressed_size(
                        a.path, a.storage_key, a.size, policy[1])
                    if estimate >= a.size:
                        skipped += 1
                        _progress("SKIP %r: no size reduction" % (key,))
                        continue
                eligible += 1
                required = _temporary_bytes(a.size, reverse)
                peak = max(peak, required)
                if not apply:
                    estimated_savings += old_id[2] - estimate
                    _progress("CANDIDATE %r logical=%d stored=%d "
                              "estimated_stored=%d temporary<=%d bytes (estimate)" %
                              (key, a.size, old_id[2], estimate, required))
                else:
                    converting = True
                    destination = (os.path.dirname(a.legacy_path) if reverse
                                   else storage_dir(env))
                    if required > _available_bytes(destination):
                        raise TracError("Insufficient temporary storage capacity")
                    stage = None
                    if reverse:
                        record = None
                        stage, new_id = _plain_candidate(a)
                        new_path = a.legacy_path
                    else:
                        record, reason = compress_candidate(
                            env, a.path, a.storage_key, a.size, policy)
                        if record is None:
                            # The real conversion found no suitable
                            # representation. Like the dry run, report it
                            # as skipped, not as an eligible candidate too.
                            eligible -= 1
                            skipped += 1
                            _progress("SKIP %r: %s" % (key, reason))
                            continue
                        new_path = record.path(env)
                        new_id = stat_identity(new_path)
                    _switch(a, record, new_path, new_id, old_id, stage)
                    changed += 1
                    savings += old_id[2] - new_id[2]
                    _progress("CONVERTED %r logical=%d before=%d after=%d "
                              "sha256=%s" %
                              (key, a.size, old_id[2], new_id[2],
                               record.sha256 if record else a._stored.sha256))
                if limit is not None and (changed if apply else eligible) >= limit:
                    break
            except (OSError, EOFError, TracError) as exc:
                errors += 1
                _progress("ERROR %r: %s" % (key, exc))
                # An attachment rejected by the read-only checks is unchanged
                # and must not keep the others from being converted. Don't
                # proceed past a failed conversion, however.
                if converting:
                    break
        _progress("scanned=%d/%d eligible=%d converted=%d skipped=%d "
                  "errors=%d logical_bytes=%d stored_bytes=%d "
                  "temporary_peak_estimate=%d estimated_payload_savings=%s "
                  "measured_payload_savings=%s" %
                  (total, len(keys), eligible, changed, skipped, errors,
                   logical, physical, peak,
                   'not estimated' if apply else estimated_savings,
                   savings if apply else 'not measured'))
    if errors:
        raise AdminCommandError("Attachment conversion has errors; "
                                "inspect the report and retained originals.")


def recover(env, args):
    AttachmentCompression(env).policy()
    apply, _ = _arguments(args, allow_limit=False)
    errors = 0
    with _maintenance_lock(env) if apply else nullcontext():
        for journal in pending_journals(env):
            try:
                key, outcome = reconcile(env, journal, apply)
                _progress("%s %r: %s" %
                          ('RECOVERED' if apply else 'RECOVERABLE', key, outcome))
            except (OSError, ValueError, KeyError, TracError) as exc:
                errors += 1
                _progress("RETAINED %r: %s" % (journal, exc))
        directory = storage_dir(env)
        if os.path.isdir(directory):
            referenced = {row[0] + '.zst' for row in
                          env.db_query("SELECT generation FROM attachment_storage")}
            # An interrupted staging before the manifest was created may
            # leave an unreferenced file. Do NOT delete these automatically.
            orphans = [name for name in os.listdir(directory)
                       if (name.endswith('.zst') or name.endswith('.tmp'))
                       and name not in referenced]
            for name in sorted(os.listdir(directory)):
                if name.startswith(UPLOAD_PREFIX):
                    _progress("Unpublished upload staging directory "
                              "(retained): %r" % name)
            if orphans:
                _progress("Unreferenced storage files (retained, inspect after "
                          "reconciling all manifests): %r" % sorted(orphans))
        # A fail-stop before journaling a reverse conversion can leave a
        # private raw stage alongside a still-valid compressed generation.
        # Legacy replacement recovery dirs are also diagnostic only here.
        for parent, dirs, files in os.walk(env.attachments_dir,
                                           followlinks=False):
            for name in list(dirs):
                if name.startswith('.replace-') or \
                        name.startswith('.attachment-change-'):
                    _progress("Retained recovery directory (inspect): %r" %
                              os.path.relpath(os.path.join(parent, name),
                                              env.attachments_dir))
                    dirs.remove(name)
                elif name == '.zstd-storage' or os.path.islink(
                        os.path.join(parent, name)):
                    dirs.remove(name)
            for name in files:
                if name.startswith(UPLOAD_PREFIX):
                    _progress("Unpublished upload staging file (retained): %r" %
                              os.path.relpath(os.path.join(parent, name),
                                              env.attachments_dir))
                elif name.startswith('.zstd-reverse-'):
                    _progress("Retained reverse staging file (inspect): %r" %
                              os.path.relpath(os.path.join(parent, name),
                                              env.attachments_dir))
    if errors:
        raise AdminCommandError("Some recovery records need manual inspection.")
