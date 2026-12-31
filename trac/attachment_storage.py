# -*- coding: utf-8 -*-
#
# Copyright (c) 2026 update it, Inc. All rights reserved.
# Licensed under the Modified BSD License (see COPYING).

"""Private, immutable generations for compressed attachment payloads.

The attachment row and public name remain unchanged. A companion DB row
selects an explicitly identified zstd generation; no file contents, extension
or magic bytes are used to guess the storage format.
"""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import errno
import hashlib
import io
import json
import os
import re
import stat
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from uuid import uuid4

from trac.config import BoolOption, ConfigurationError, IntOption, ListOption
from trac.core import Component, TracError
from trac.util import getuser
from trac.util.translation import _

CHUNK = 128 * 1024
# Cap both encoder window and decoder window; the user's level is a preset,
# not a request for an unbounded memory allocation.
WINDOW_LOG = 27
# PNG, JPEG and GIF are not listed: screenshots often get noticeably smaller,
# and a file which doesn't is stored uncompressed anyway.
DEFAULT_IGNORE = (
    '.zst,.zstd,.zip,.gz,.gzip,.tgz,.bz2,.tbz,.tbz2,.xz,.txz,.tzst,'
    '.7z,.rar,.lz4,.lzma,.br,.z,.svgz,.jar,.war,.apk,.epub,.docx,.docm,'
    '.xlsx,.xlsm,.pptx,.pptm,.odt,.ods,.odp,.webp,'
    '.avif,.heic,.heif,.mp3,.aac,.m4a,.ogg,.opus,.flac,.mp4,.m4v,.mov,'
    '.webm,.mkv')
_TOKEN = re.compile(r'[0-9a-f]{32}\Z')
_DIGEST = re.compile(r'[0-9a-f]{64}\Z')
_EXTENSION = re.compile(r'(?:\.[a-z0-9]+)+\Z')


def require_zstd():
    try:
        from compression import zstd
    except ImportError as exc:
        raise TracError(_("Python 3.14 or later with compression.zstd "
                          "is required. Install a CPython build with zstd "
                          "support.")) from exc
    return zstd


class AttachmentCompression(Component):
    compression_enabled = BoolOption('attachment', 'compression_enabled',
                                      'true',
        """Compress new attachment payloads using Zstandard when smaller.
        Disabling this option does not affect reading existing attachments.""")
    compression_level = IntOption('attachment', 'compression_level', 1,
        """Zstandard compression level (1–22, subject to runtime support).
        A higher level can require more CPU time and memory.""")
    compression_ignore_extensions = ListOption(
        'attachment', 'compression_ignore_extensions', DEFAULT_IGNORE.split(','),
        doc="""Comma-separated, case-insensitive filename suffixes to skip
        when compressing attachments, including multipart suffixes.""")

    def policy(self):
        zstd = require_zstd()
        raw = self.config.get('attachment', 'compression_enabled').strip().lower()
        # BoolOption alone silently treats unrecognised strings as False.
        if raw not in ('true', 'false', 'yes', 'no', 'on', 'off',
                       'enabled', 'disabled', '1', '0'):
            raise ConfigurationError(_("[attachment] compression_enabled "
                                       "must be a boolean"))
        enabled = raw in ('true', 'yes', 'on', 'enabled', '1')
        level = self.compression_level
        lo, hi = zstd.CompressionParameter.compression_level.bounds()
        if not max(1, lo) <= level <= min(22, hi):
            raise ConfigurationError(_("[attachment] compression_level "
                                       "must be between %(lo)s and %(hi)s",
                                       lo=max(1, lo), hi=min(22, hi)))
        extensions = tuple(sorted(set(ext.lower() for ext in
                                      self.compression_ignore_extensions)))
        for ext in extensions:
            if not _EXTENSION.fullmatch(ext):
                raise ConfigurationError(_("[attachment] "
                                           "compression_ignore_extensions: "
                                           "invalid suffix %(suffix)s",
                                           suffix=ext))
        return enabled, level, extensions


def skip_reason(policy, filename, size):
    enabled, level, extensions = policy
    if not enabled:
        return 'disabled'
    if filename.lower().endswith(extensions):
        return 'excluded'
    # Compression cannot justify the physical overhead for these tiny
    # attachments. Larger files must still pass the measured size gate.
    if size < 256:
        return 'too small'
    return None


@dataclass(frozen=True)
class Stored:
    generation: str
    sha256: str
    stored_size: int

    def __post_init__(self):
        if not _TOKEN.fullmatch(self.generation or '') or \
                not _DIGEST.fullmatch(self.sha256 or '') or \
                not isinstance(self.stored_size, int) or self.stored_size < 0:
            raise TracError(_("Invalid attachment storage metadata"))

    def path(self, env):
        return os.path.join(storage_dir(env), self.generation + '.zst')

    def values(self):
        return self.generation, self.sha256, self.stored_size


def storage_dir(env, create=False):
    path = os.path.join(env.attachments_dir, '.zstd-storage')
    if create:
        os.makedirs(path, mode=0o700, exist_ok=True)
    if os.path.lexists(path) and not stat.S_ISDIR(os.lstat(path).st_mode):
        raise TracError(_("Invalid attachment storage directory"))
    return path


def identity(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def sync_dir(path):
    # Windows does not support fsync on directories through os.open.
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
        try:
            os.fsync(fd)
        except OSError as e:
            # Some filesystems (e.g. shared folders of virtual machines)
            # can't sync a directory at all. Don't refuse attachments there.
            # An actual I/O error must still be reported.
            if e.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
        finally:
            os.close(fd)


def is_redirected(directory):
    # On Windows, the path of the environment is in lower case, while
    # realpath() returns the case used on the disk.
    return os.path.normcase(os.path.realpath(directory)) != \
           os.path.normcase(os.path.abspath(directory))


def checked_open(path):
    if is_redirected(os.path.dirname(path)):
        raise TracError(_("Attachment path is redirected"))
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode):
        raise TracError(_("Attachment storage is not a regular file"))
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_BINARY', 0) |
                 getattr(os, 'O_NOFOLLOW', 0))
    f = os.fdopen(fd, 'rb')
    if identity(os.fstat(f.fileno())) != identity(info):
        f.close()
        raise TracError(_("Attachment storage changed while opening"))
    return f


def _sized_chunks(stream, expected):
    """Read no more than the declared length plus the EOF probe."""
    remaining = expected
    if remaining < 0:
        raise TracError(_("Invalid attachment content size"))
    while True:
        data = stream.read(min(CHUNK, remaining + 1))
        if not data:
            break
        remaining -= len(data)
        if remaining < 0:
            raise TracError(_("Attachment content exceeds its recorded size"))
        yield data
    if remaining:
        raise TracError(_("Attachment content size differs from its record"))


def copy_sized(stream, expected, output):
    for data in _sized_chunks(stream, expected):
        output.write(data)


def _hash_chunks(chunks, output=None):
    digest = hashlib.sha256()
    for data in chunks:
        digest.update(data)
        if output is not None:
            output.write(data)
    return digest.hexdigest()


def copy_hash(stream, expected, output=None):
    return _hash_chunks(_sized_chunks(stream, expected), output)


def plain_hash(path, size):
    with checked_open(path) as stream:
        return copy_hash(stream, size)


def _decoded_chunks(zstd, source, size):
    # Only translates errors of reading. A full disk while the caller writes
    # the content elsewhere must not look like a damaged attachment.
    options = {zstd.DecompressionParameter.window_log_max: WINDOW_LOG}
    try:
        with zstd.open(source, 'rb', options=options) as reader:
            yield from _sized_chunks(reader, size)
    except (OSError, EOFError, zstd.ZstdError) as exc:
        raise TracError(_("Could not decompress attachment")) from exc


def decode(env, record, size, output=None, *, with_mtime=False,
           source_path=None):
    """Read and verify the complete logical payload, optionally copying it."""
    zstd = require_zstd()
    with checked_open(source_path or record.path(env)) as source:
        source_stat = os.fstat(source.fileno())
        if source_stat.st_size != record.stored_size:
            raise TracError(_("Compressed attachment size does not match "
                              "its storage metadata"))
        digest = _hash_chunks(_decoded_chunks(zstd, source, size), output)
    if digest != record.sha256:
        raise TracError(_("Attachment content checksum mismatch"))
    return (digest, source_stat.st_mtime) if with_mtime else digest


# Has a visible name while it is open on Windows, and briefly on filesystems
# without unnamed temporary files. Not a part of the stored attachments.
READ_PREFIX = 'read-'


def opened_payload(env, record, size):
    # A verified, seekable file supports MIME sniffing, preview, ZIP and
    # CLI callers. Prefer the attachment filesystem so normal readers
    # don't consume system temp space. A read-only mount or service user
    # should still be able to read a generation it can open. Never retry
    # a full disk, a failed read, or a verification error elsewhere.
    directory = storage_dir(env)
    try:
        stream = TemporaryFile(prefix=READ_PREFIX, dir=directory)
    except OSError as e:
        if e.errno not in (errno.EROFS, errno.EACCES, errno.EPERM):
            raise
        stream = TemporaryFile(prefix='trac-attachment-read-')
    try:
        _, stream.attachment_mtime = decode(env, record, size, stream,
                                           with_mtime=True)
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise


class AttachmentAccessError(TracError):
    """The access attributes of a file cannot be preserved on its copy."""


def _linux_xattrs(path):
    # Read strictly: a missing permission must never be mistaken for an
    # absent attribute. Do not log any potentially private values.
    try:
        try:
            names = os.listxattr(path, follow_symlinks=False)
        except OSError as e:
            # There are no attributes at all on e.g. some network filesystems.
            if e.errno == errno.ENOTSUP:
                return {}
            raise
        return {name: os.getxattr(path, name, follow_symlinks=False)
                for name in names}
    except PermissionError as e:
        # Lack of access is not an empty ACL, including when reading the
        # source before copying or verifying the destination afterwards.
        # Only an unpublished new upload may retain its original raw file.
        raise AttachmentAccessError(
            _("Cannot read the attachment attributes: %(error)s",
              error=e.strerror or str(e))) from e


def _transferable(name):
    # Do not copy capabilities, integrity signatures or arbitrary
    # security metadata to a different physical representation.
    return name == 'system.posix_acl_access' or name.startswith('user.')


def preserve_access(source, path, info, *, strict=True):
    """Preserve ownership, mode, and on Linux the access ACL. Work
    exclusively on the unpublished replacement, never on the source.

    Fail closed if anything cannot be transferred and verified safely.
    With `strict=False`, for new content which replaces the source, accept
    the owner and the system attributes that any new file gets here, if the
    service is not allowed to change them.
    """
    linux = sys.platform.startswith('linux')
    if linux:
        expected = _linux_xattrs(source)
    try:
        if hasattr(os, 'chown'):
            current = os.stat(path)
            if (current.st_uid, current.st_gid) != (info.st_uid, info.st_gid):
                try:
                    os.chown(path, info.st_uid, info.st_gid)
                except PermissionError:
                    if strict:
                        raise
                    try:
                        os.chown(path, -1, info.st_gid)
                    except PermissionError:
                        pass  # Not a member of that group either.
        os.chmod(path, stat.S_IMODE(info.st_mode))
        if linux:
            actual = _linux_xattrs(path)
            for name in expected.keys() | actual.keys():
                if expected.get(name) == actual.get(name):
                    continue
                if not _transferable(name):
                    if strict:
                        raise AttachmentAccessError(
                            _("Cannot safely preserve attachment attribute "
                              "%(name)s", name=name))
                elif name in expected:
                    os.setxattr(path, name, expected[name],
                                follow_symlinks=False)
                else:
                    os.removexattr(path, name, follow_symlinks=False)
    except OSError as e:
        raise AttachmentAccessError(
            _("Cannot preserve the attachment permissions: %(error)s",
              error=e.strerror or str(e))) from e
    if linux:
        def visible(attributes):
            return {name: value for name, value in attributes.items()
                    if strict or _transferable(name)}
        restat = os.lstat(path)
        if visible(_linux_xattrs(path)) != visible(expected) or \
                stat.S_IMODE(restat.st_mode) != stat.S_IMODE(info.st_mode) or \
                strict and (restat.st_uid, restat.st_gid) != \
                (info.st_uid, info.st_gid):
            raise AttachmentAccessError(
                _("Attachment permissions or attributes changed during the "
                  "copy"))


def exchange_files(first, second):
    """Atomically swap the names, keeping both file identities intact."""
    # Used only when neither hard links nor a permission-preserving backup
    # are possible. Never emulate this with two ordinary renames: readers
    # would see a missing attachment, and a crash could leave it missing.
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform.startswith('linux'):
            fn = libc.renameat2
            fn.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                           ctypes.c_char_p, ctypes.c_uint)
            args = (-100, os.fsencode(first), -100, os.fsencode(second), 2)
            # AT_FDCWD, RENAME_EXCHANGE from the Linux UAPI.
        elif sys.platform == 'darwin':
            fn = libc.renamex_np
            fn.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
            args = (os.fsencode(first), os.fsencode(second), 2)  # RENAME_SWAP
        else:
            raise AttributeError
    except (ImportError, AttributeError) as e:
        raise OSError(errno.ENOTSUP, 'atomic file exchange unavailable') from e
    fn.restype = ctypes.c_int
    if fn(*args) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def preserve_stat(source, path, info):
    preserve_access(source, path, info)
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))


def _compression_options(zstd, level, size):
    return {
        zstd.CompressionParameter.compression_level: level,
        zstd.CompressionParameter.window_log: min(
            WINDOW_LOG, max(10, (size-1).bit_length()),
            20 if level <= 3 else 23 if level <= 10 else
            25 if level <= 19 else WINDOW_LOG),
        zstd.CompressionParameter.checksum_flag: 1,
    }


def _metadata_overhead(key):
    return 256 + sum(len(part.encode('utf-8')) for part in key)


def estimate_compressed_size(source_path, key, size, level):
    """Measure compression output in a counting sink, without writing data.

    Includes a conservative DB metadata allowance in the acceptance check,
    and the allocation unit where it explains the size of the source on disk.
    Cannot predict the actual filesystem allocation or DB growth.
    """
    class Counter(io.RawIOBase):
        count = 0

        def writable(self):
            return True

        def write(self, buffer):
            self.count += len(buffer)
            return len(buffer)

    zstd = require_zstd()
    counter = Counter()
    with checked_open(source_path) as source:
        before = os.fstat(source.fileno())
        if getattr(before, 'st_blocks', None) == 0:
            return size  # A sparse/inline file occupies no data blocks.
        with zstd.open(counter, 'wb', options=_compression_options(
                zstd, level, size)) as writer:
            copy_hash(source, size, writer)
        if identity(os.lstat(source_path)) != identity(before):
            raise TracError(_("Attachment changed during compression estimate"))
        blocks = getattr(before, 'st_blocks', None)
        if blocks is not None and hasattr(os, 'fstatvfs'):
            # Converting rejects a generation which occupies as many blocks.
            unit = os.fstatvfs(source.fileno()).f_frsize
            if unit:
                data_blocks = -(-size // unit)
                same_data_units = -(-counter.count // unit) >= data_blocks
                allocated = blocks * 512
                if same_data_units and allocated == data_blocks * unit:
                    return size
                if (same_data_units and allocated > data_blocks * unit and
                        sys.platform.startswith('linux')):
                    # Extra blocks can store attributes which travel with
                    # the file, not data the encoder can reclaim. Names
                    # suffice for this estimate; only apply reads values.
                    try:
                        names = os.listxattr(source.fileno())
                    except OSError as e:
                        if e.errno not in (errno.ENOTSUP, errno.EACCES,
                                           errno.EPERM):
                            raise
                    else:
                        if any(_transferable(name) for name in names):
                            return size
    return (counter.count if counter.count + _metadata_overhead(key) < size
            else size)


def _write_generation(env, source_path, key, size, level, directory=None):
    """Create a durable candidate, verify decompressed hash and size.

    Return None if the candidate saves no space. The source is untouched.
    """
    zstd = require_zstd()
    directory = directory or storage_dir(env, create=True)
    sync_dir(env.attachments_dir)
    token = uuid4().hex
    stage = os.path.join(directory, token + '.tmp')
    target = os.path.join(directory, token + '.zst')
    installed = False
    try:
        with checked_open(source_path) as source:
            original = os.fstat(source.fileno())
            options = _compression_options(zstd, level, size)
            with open(stage, 'xb') as fileobj:
                with zstd.open(fileobj, 'wb', options=options) as writer:
                    digest = copy_hash(source, size, writer)
                fileobj.flush()
                os.fsync(fileobj.fileno())
            if identity(os.lstat(source_path)) != identity(original):
                raise TracError(_("Attachment changed during compression"))

        compressed = os.stat(stage)
        # Include a conservative estimate for the extra DB row and index.
        overhead = _metadata_overhead(key)
        if compressed.st_size + overhead >= size or \
                getattr(original, 'st_blocks', None) is not None and \
                compressed.st_blocks >= original.st_blocks:
            return None
        with open(stage, 'r+b') as fileobj:
            preserve_stat(source_path, stage, original)
            os.fsync(fileobj.fileno())
            # ACLs and user attributes may allocate additional blocks. Only
            # accept real savings on the finished, durable candidate.
            if (getattr(original, 'st_blocks', None) is not None and
                    os.fstat(fileobj.fileno()).st_blocks >= original.st_blocks):
                return None
        # UUID namespace and exclusive staging; never overwrite old payload.
        if os.path.lexists(target):
            raise TracError(_("Attachment storage generation already exists"))
        os.rename(stage, target)
        installed = True
        sync_dir(directory)
        record = Stored(token, digest, compressed.st_size)
        decode(env, record, size, source_path=target)
        return record
    except BaseException:
        # No DB reference has been installed. This path was created solely
        # for this attempt; the original remains intact.
        if installed:
            os.unlink(target)
            sync_dir(directory)
        raise
    finally:
        if os.path.exists(stage):
            os.unlink(stage)


def compress_candidate(env, source_path, key, size, policy):
    reason = skip_reason(policy, key[2], size)
    if not reason and is_redirected(os.path.dirname(source_path)):
        # Plain storage supports a resource directory which is a symbolic
        # link. The recovery of a generation switch does not.
        reason = 'redirected directory'
    if reason:
        return None, reason
    record = _write_generation(env, source_path, key, size, policy[1])
    return record, None if record else 'no size reduction'


UPLOAD_PREFIX = '.trac-upload-'


@contextmanager
def prepared_upload(env, directory, key, fileobj, size, policy):
    """Prepare private, verified files on their respective target volumes.

    Filenames beginning with UPLOAD_PREFIX are not attachment paths. Only
    uncommitted scratch may live here; recovery must never refer to it.
    """
    with ExitStack() as stack:
        def scratch(parent):
            # Clean-up may follow the commit. Its failure, e.g. because a
            # virus scanner keeps a file open on Windows, must not be
            # reported as a failed upload. Recover lists what is left.
            return stack.enter_context(TemporaryDirectory(
                dir=parent, prefix=UPLOAD_PREFIX,
                ignore_cleanup_errors=True))
        # Create the plaintext in its actual destination directory, so it
        # inherits the same ACL as an ordinary uncompressed attachment
        # (in particular, not the restricted DACL of a Windows temp dir).
        # Start with the logical resource hash. Hotcopy can then recognise
        # a private upload even when a relative directory link exposes it
        # at a different location in the environment tree. Don't make the
        # name longer than that of a stored attachment: the path of the
        # environment may leave no room for it on Windows. Use 40
        # characters in total, like a stored name without an extension.
        raw = os.path.join(directory, UPLOAD_PREFIX +
                           os.path.basename(directory)[:12] +
                           uuid4().hex[-15:])

        def discard_raw():
            try:
                os.unlink(raw)
            except FileNotFoundError:
                pass  # It was published by rename.
            except OSError:
                env.log.warning("Could not clean up attachment upload %s",
                                raw, exc_info=True)

        with open(raw, 'xb') as stream:
            stack.callback(discard_raw)
            # CLI inputs can change after their size was obtained. Stop on
            # the first extra byte, without staging the rest on disk.
            copy_sized(fileobj, size, stream)
            stream.flush()
            if os.fstat(stream.fileno()).st_size != size:
                raise TracError(_("Attachment upload size has changed."))
            os.fsync(stream.fileno())
        record = staged = verified = None
        if not skip_reason(policy, key[2], size) and not is_redirected(directory):
            try:
                folder = scratch(storage_dir(env, create=True))
            except PermissionError as e:
                # Never fall back to plain storage: this is a defect of the
                # installation, which would silently disable compression.
                env.log.error("The user %s requires read and write "
                              "permissions to the attachment storage "
                              "directory %s", getuser(), storage_dir(env),
                              exc_info=True)
                raise TracError(_("The attachment can't be stored, because "
                                  "Trac has no access to its attachment "
                                  "storage. Contact the administrator.")) \
                    from e
            try:
                record = _write_generation(env, raw, key, size, policy[1],
                                           folder)
            except AttachmentAccessError as e:
                # Don't refuse the upload. It can be stored uncompressed.
                env.log.warning("Storing the attachment %r uncompressed: %s",
                                key, e)
            if record:
                staged = os.path.join(folder, record.generation + '.zst')
                verified = stat_identity(staged)
        yield raw, record, staged, verified


def candidate_fits(record, key, size, policy):
    # A filename collision can change the final suffix or overhead.
    return (record is not None and not skip_reason(policy, key[2], size) and
            record.stored_size + _metadata_overhead(key) < size)


def remove_owned(path, expected):
    """Remove only the exact file we observed, never an unrelated replacement."""
    if expected is None:
        return
    if is_redirected(os.path.dirname(path)):
        raise TracError(_("Attachment recovery path is redirected"))
    try:
        observed = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(observed.st_mode) or identity(observed) != tuple(expected):
        raise TracError(_("Attachment recovery path changed: %(path)s",
                          path=path))
    os.unlink(path)
    sync_dir(os.path.dirname(path))


def is_referenced(env, generation):
    return bool(env.db_query(
        "SELECT 1 FROM attachment_storage WHERE generation=%s",
        (generation,)))


def check_unreferenced(env, path):
    if os.path.dirname(path) == storage_dir(env) and path.endswith('.zst'):
        if is_referenced(env, os.path.basename(path)[:-4]):
            raise TracError(_("Attachment generation is still referenced"))


def remove_unreferenced(env, path, expected):
    check_unreferenced(env, path)
    remove_owned(path, expected)


def storage_path_exists(path):
    """Check a proposed storage name without hiding filesystem errors.

    A compressed name still needs to be usable for reverse conversion.
    lstat may stop at a missing resource directory before inspecting the
    final component. In that case also check that component on the nearest
    existing ancestor, without creating a directory or a temporary file.
    """
    probe = path
    while True:
        try:
            os.lstat(probe)
            return probe == path
        except OSError as exc:
            if exc.errno == errno.ENAMETOOLONG or \
                    getattr(exc, 'winerror', None) == 206:
                raise TracError(_("Attachment storage path is too long. "
                                  "Shorten the filename or extension.")) from exc
            if not isinstance(exc, FileNotFoundError):
                raise
        parent, name = os.path.split(probe)
        if os.path.isdir(parent) or parent == os.path.dirname(parent):
            return False
        probe = os.path.join(os.path.dirname(parent), name)


def stat_identity(path):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode):
        raise TracError(_("Attachment storage is not a regular file"))
    return identity(st)


def row_state(env, key):
    rows = env.db_query("""
        SELECT COALESCE(a.time, 0), COALESCE(a.size, 0),
               s.generation, s.sha256, s.stored_size
        FROM attachment a LEFT JOIN attachment_storage s
          ON a.type=s.type AND a.id=s.id AND a.filename=s.filename
        WHERE a.type=%s AND a.id=%s AND a.filename=%s
        """, key)
    return list(rows[0]) if rows else None


def generation_has_state(env, state):
    """A move can change the key while retaining the same generation."""
    if state is None or state[2] is None:
        return False
    rows = env.db_query("""
        SELECT COALESCE(a.time, 0), COALESCE(a.size, 0),
               s.generation, s.sha256, s.stored_size
        FROM attachment_storage s JOIN attachment a
          ON a.type=s.type AND a.id=s.id AND a.filename=s.filename
        WHERE s.generation=%s
        """, (state[2],))
    return len(rows) == 1 and list(rows[0]) == state


def set_record(db, key, record):
    where = " WHERE type=%s AND id=%s AND filename=%s"
    db("DELETE FROM attachment_storage" + where, key)
    if record is not None:
        db("""INSERT INTO attachment_storage
              (type,id,filename,generation,sha256,stored_size)
              VALUES (%s,%s,%s,%s,%s,%s)""", (*key, *record.values()))


class StorageTransition:
    """Durable description of a pointer switch.

    Both byte representations remain until the transaction outcome is known.
    An interrupted/ambiguous switch can be reconciled offline, by comparing
    the durable DB row with the recorded before/after states.
    """
    @staticmethod
    def prepare(env, old_state, new_state, old_path, new_path,
                *, verified_new=None):
        """Capture the identities and digests used in the recovery journal.

        For replacements the payload-sized work is done before taking the
        database writer lock. The caller pins the DB revision separately;
        the constructor rechecks both file identities under that lock.
        """
        old_identity = stat_identity(old_path) if old_path else None
        new_identity = stat_identity(new_path) if new_path else None
        if new_path and new_identity is None:
            raise TracError(_("New attachment generation is missing"))
        # Record the logical checksum of any plaintext representation.
        # Compressed representations already carry it in the DB state.
        # The old file is hashed as it is, because a legacy record may have
        # a wrong size, which must not prevent replacing the attachment.
        old_digest = (old_state[3] if old_state and old_state[2] else
                      plain_hash(old_path, old_identity[2])
                      if old_state is not None and old_identity is not None
                      else None)
        if verified_new is not None:
            # The private candidate was decoded and verified before it was
            # renamed on the same volume. Recheck its identity after rename.
            if new_state[2] is None or new_identity != verified_new:
                raise TracError(_("Verified attachment generation changed"))
            new_digest = new_state[3]
        else:
            new_digest = (_digest_state(env, new_path, new_state)
                          if new_state is not None else None)
        return old_identity, new_identity, old_digest, new_digest

    def __init__(self, env, key, old_state, new_state, old_path, new_path,
                 *, inserted=False, pending_new=None, verified_new=None,
                 prepared=None, unpublished=None):
        self.env = env
        self.key = tuple(key)
        self.old_state = old_state
        self.new_state = new_state
        self.old_path = old_path
        self.new_path = new_path
        self.pending_new = pending_new
        if (pending_new is not None or unpublished is not None) and \
                storage_path_exists(new_path):
            raise TracError(_("Attachment storage path already exists; "
                              "inspect the recovery records"))
        self.inserted = inserted
        # A fresh generation is still private: its immutable identity is
        # recorded against the final name *before* it is renamed there.
        # Recovery never depends on scratch existing after a restart.
        physical = unpublished or pending_new or new_path
        if prepared is None:
            prepared = self.prepare(env, old_state, new_state, old_path,
                                    physical, verified_new=verified_new)
        elif (stat_identity(old_path) if old_path else None,
              stat_identity(physical) if physical else None) != prepared[:2]:
            raise TracError(_("Attachment changed during replacement"))
        self.old_identity, self.new_identity, old_digest, new_digest = prepared
        directory = storage_dir(env, create=True)
        self.journal = os.path.join(directory, uuid4().hex + '.json')

        def relative(path):
            # Portable even when a Windows backup is restored on POSIX.
            if path is not None:
                native = os.path.relpath(path, env.attachments_dir)
                return native.replace(os.sep, '/')

        payload = dict(key=self.key, before=old_state, after=new_state,
                       old_path=relative(old_path),
                       new_path=relative(new_path),
                       old_identity=self.old_identity,
                       new_identity=self.new_identity, inserted=inserted,
                       old_digest=old_digest, new_digest=new_digest,
                       pending_new=relative(pending_new))
        self.payload = payload
        # Publish only a complete, durable journal; a crash while writing
        # its temporary name cannot be mistaken for a valid transition.
        temporary = self.journal + '.tmp'
        try:
            with open(temporary, 'x', encoding='utf-8') as journal:
                json.dump(payload, journal, ensure_ascii=False)
                journal.flush()
                os.fsync(journal.fileno())
            os.rename(temporary, self.journal)
            sync_dir(directory)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def publish_generation(self, source):
        """Only publish a verified private frame once its journal is durable."""
        if stat_identity(source) != self.new_identity:
            raise TracError(_("Verified attachment generation changed"))
        if os.path.lexists(self.new_path):
            raise TracError(_("Attachment generation already exists"))
        os.rename(source, self.new_path)
        sync_dir(os.path.dirname(self.new_path))

    def publish_pending(self, *, offline=False, source=None):
        """Publish verified staged plain bytes without losing an old file."""
        # Explicit migration stages survive in the journal. An online
        # replacement uses private scratch: rollback only needs the old
        # generation, and commit only needs the installed legacy path.
        source = source or self.pending_new
        if source is None:
            return
        if os.path.lexists(self.new_path):
            raise TracError(_("Legacy attachment path already exists"))
        if stat_identity(source) != self.new_identity:
            raise TracError(_("Staged attachment changed"))
        try:
            os.link(source, self.new_path)
        except FileExistsError:
            raise
        except OSError:
            # Windows rename refuses to replace a destination. On POSIX,
            # the offline maintenance lock + stopped writers are required
            # for the no-hardlink case; never overwrite in the online path.
            if os.name != 'nt' and not offline:
                raise TracError(_("Cannot atomically install plain attachment "
                                  "on this filesystem while online"))
            if os.path.lexists(self.new_path):
                raise TracError(_("Legacy attachment path already exists"))
            os.rename(source, self.new_path)
        else:
            os.unlink(source)
        sync_dir(os.path.dirname(self.new_path))
        if stat_identity(self.new_path) != self.new_identity:
            raise TracError(_("Installed plain attachment changed"))

    def _remove_journal(self):
        os.unlink(self.journal)
        sync_dir(os.path.dirname(self.journal))

    def discard_insertion(self):
        """Clean up an insertion which is confirmed not to be stored. The
        caller removes the uploaded file."""
        if os.path.exists(self.journal):
            remove_unreferenced(self.env, self.new_path, self.new_identity)
            self._remove_journal()

    def _finish_unless_committed(self):
        """Undo the switch if the database confirms, after a failed commit,
        that the old state is still current.

        Otherwise the user's retry would change the record again, and the
        recovery could no longer tell the outcome of this switch.
        """
        if self.old_state is None:
            return False  # See `Attachment.discard_uncommitted`.
        with self.env.db_transaction as db:
            # The row lock waits for a commit which is still in progress.
            db("""UPDATE attachment SET time=time
                  WHERE type=%s AND id=%s AND filename=%s""", self.key)
            confirmed = row_state(self.env, self.key) == self.old_state
            if confirmed:
                self.finish('rollback')
            # Nothing to commit, which could fail for the same reason.
            db.rollback()
        return confirmed

    def finish(self, outcome):
        if outcome == 'check' and self._finish_unless_committed():
            return
        if outcome == 'committed':
            # A callback may run after a later DB mutation; do not guess
            # from the exception or the mere existence of either file.
            current = (row_state(self.env, self.key) == self.new_state or
                       generation_has_state(self.env, self.new_state))
            # The commit is certain. If no record uses the new generation any
            # more, a later change has superseded it, and owns its removal.
            # Likewise, the name of a deleted attachment can be in use again.
            superseded = self.new_state is None or \
                self.new_state[2] is not None and \
                not is_referenced(self.env, self.new_state[2])
            if not current and not superseded:
                self.env.log.warning("Attachment storage recovery retained at %s",
                                     self.journal)
                return
            if current and self.new_state is not None:
                if _digest_state(self.env, self.new_path, self.new_state) != \
                        self.payload['new_digest']:
                    raise TracError(_("Attachment changed after commit"))
            if self.old_path:
                remove_unreferenced(self.env, self.old_path, self.old_identity)
            self._remove_journal()
        elif outcome == 'rollback':
            # The DB has confirmed rollback; do not discard a generation
            # still referenced by any attachment key.
            if self.new_path:
                remove_unreferenced(self.env, self.new_path, self.new_identity)
            if self.pending_new:
                remove_owned(self.pending_new, self.new_identity)
            if self.inserted and self.old_path:
                remove_owned(self.old_path, self.old_identity)
            self._remove_journal()
        else:
            self.env.log.warning("Uncertain attachment storage transaction; "
                                 "recovery retained at %s", self.journal)


def _digest_state(env, path, state):
    if state is None:
        return None
    if state[2] is not None:
        return decode(env, Stored(*state[2:]), state[1])
    return plain_hash(path, state[1])


def pending_journals(env):
    directory = storage_dir(env)
    if not os.path.isdir(directory):
        return []
    return [os.path.join(directory, name) for name in sorted(os.listdir(directory))
            if re.fullmatch(r'[0-9a-f]{32}\.json', name)]


def reconcile(env, journal, apply=False):
    """Explicit offline recovery; never guess when a later mutation occurred."""
    from trac.attachment import Attachment
    with checked_open(journal) as f:
        if os.fstat(f.fileno()).st_size > 1024 * 1024:
            raise TracError(_("Invalid attachment recovery record"))
        data = json.load(f)
    key = tuple(data['key'])
    if len(key) != 3 or not all(isinstance(part, str) for part in key):
        raise TracError(_("Invalid attachment recovery identifier"))
    legacy = Attachment._get_path(env.attachments_dir, *key)
    if os.path.commonpath([env.attachments_dir, legacy]) != env.attachments_dir:
        raise TracError(_("Invalid recovery path"))
    before, after = data['before'], data['after']

    def native_paths(relative):
        # Old journals use the writer's OS separator. First try the exact
        # native spelling (a backslash is legal in a POSIX filename), then
        # the other OS spelling. Only known attachment paths may match.
        if not isinstance(relative, str):
            raise TracError(_("Invalid attachment recovery path"))
        other = '/' if os.sep == '\\' else '\\'
        return relative, relative.replace(other, os.sep)

    def get_path(relative, state):
        if relative is None:
            if state is not None:
                raise TracError(_("Missing attachment recovery path"))
            return None
        expected = (Stored(*state[2:]).path(env)
                    if state is not None and state[2] is not None else legacy)
        native = os.path.relpath(expected, env.attachments_dir)
        if native not in native_paths(relative):
            raise TracError(_("Invalid attachment recovery path"))
        # Reject symlinked parent directories, not just the final component.
        if is_redirected(os.path.dirname(expected)):
            raise TracError(_("Attachment recovery path is redirected"))
        return expected

    old = get_path(data['old_path'], before)
    new = get_path(data['new_path'], after)
    stage = None
    if data.get('pending_new'):
        parent = os.path.dirname(legacy)
        for relative in native_paths(data['pending_new']):
            candidate = os.path.normpath(os.path.join(env.attachments_dir,
                                                      relative))
            if os.path.relpath(candidate, env.attachments_dir) != relative:
                continue
            directory, name = os.path.split(candidate)
            if ((directory == parent and name.startswith('.zstd-reverse-')) or
                    (os.path.dirname(directory) == parent and
                     os.path.basename(directory).startswith('.replace-') and
                     name == 'new')):
                stage = candidate
                break
        else:
            raise TracError(_("Invalid staged attachment recovery path"))
        if is_redirected(directory):
            raise TracError(_("Staged attachment recovery path redirected"))
    # The raw file of an insertion has the content of the new generation.
    old_digest = data['new_digest'] if data['inserted'] else data['old_digest']
    current = row_state(env, key)
    # A deleted attachment's name can be in use again. Its generation, which
    # is never reused, proves the deletion once no record refers to it.
    deleted = after is None and before is not None and \
        before[2] is not None and not is_referenced(env, before[2])
    if current == after or generation_has_state(env, after) or deleted:
        if after is not None and _digest_state(env, new, after) != \
                data['new_digest']:
            raise TracError(_("Current attachment checksum mismatch"))
        removals = [(old, data['old_identity'], before, old_digest)]
        outcome = 'committed'
    elif current == before:
        # The file may have been missing before the change already.
        if before is not None and data['old_identity'] is not None and \
                (_digest_state(env, old, before) if before[2] is not None else
                 plain_hash(old, data['old_identity'][2])) != \
                data['old_digest']:
            raise TracError(_("Original attachment checksum mismatch"))
        removals = [(new, data['new_identity'], after, data['new_digest'])]
        if data['inserted']:
            removals.append((old, data['old_identity'], before, old_digest))
        outcome = 'rolled back'
    else:
        raise TracError(_("Attachment recovery state is ambiguous; "
                          "all files retained"))
    if stage:
        removals.append((stage, data['new_identity'], None, data['new_digest']))
    observed = []
    for path, expected, state, digest in removals:
        if path and expected is not None:
            # The generation may have moved, and a later plaintext upload
            # may now own this same pathname. Equal contents (or even a
            # reused inode) are not evidence that this file can be removed.
            # Recovery runs offline with all writers stopped.
            if path == legacy and current is not None and current[2] is None:
                continue
            check_unreferenced(env, path)
            try:
                actual = stat_identity(path)
            except OSError as e:
                # Older compressed rows could name a plaintext destination
                # whose basename exceeds NAME_MAX. Only skip that impossible
                # file after verifying the rolled-back compressed source.
                # ENAMETOOLONG for the full path alone is not proof.
                if (e.errno != errno.ENAMETOOLONG or path != new or
                        path != legacy or outcome != 'rolled back' or
                        before is None or before[2] is None or
                        data['old_identity'] is None or
                        not hasattr(os, 'pathconf')):
                    raise
                limit = os.pathconf(os.path.dirname(path), 'PC_NAME_MAX')
                if 0 < limit < len(os.fsencode(os.path.basename(path))):
                    continue
                raise
            # The device number is not stable across a reboot, and a restored
            # backup has other inodes. There, the content is the identity.
            if actual is not None and actual[1:] != tuple(expected[1:]) and \
                    (digest is None or digest != (
                        _digest_state(env, path, state)
                        if state is not None and state[2] is not None else
                        plain_hash(path, expected[2]))):
                raise TracError(_("Attachment recovery path changed"))
            observed.append((path, actual))
    if apply:
        for path, actual in observed:
            remove_unreferenced(env, path, actual)
        os.unlink(journal)
        sync_dir(os.path.dirname(journal))
    return key, outcome
