#!/usr/bin/env python3
# Copyright (c) 2026 update it, Inc. All rights reserved.
# Licensed under the Modified BSD License (see COPYING).
"""Compare one synthetic attachment under a selected storage policy.

Run each invocation in a separate process, e.g.:
    python contrib/benchmark-attachment-storage.py log 0
    python contrib/benchmark-attachment-storage.py log 1
Zero disables compression. No supplied/production attachment data is used.
The output is payload size (and allocation where available), gross process
peak RSS, and save/read time including verification and database operations.
"""
import argparse
import hashlib
import io
import json
import os
import random
import struct
import sys
import tempfile
import time
import zipfile
import zlib

from trac.attachment import Attachment
from trac.env import Environment
from trac.wiki.model import WikiPage

try:
    import resource
except ImportError:
    resource = None


def sample(kind):
    if kind == 'log':
        payload = ''.join(
            f'2026-12-29T12:{i % 60:02d}:01 INFO request={i:06d} success '
            f'path=/wiki/ExamplePage duration={i % 57}ms\n'
            for i in range(26000)).encode()
        return 'access.log', payload
    if kind == 'binary':
        return 'random.bin', random.Random(17).randbytes(2 * 1024 * 1024)
    if kind == 'zip':
        # A synthetic ZIP container with Office-like names.
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr('word/document.xml',
                       '<p>compressed document with text</p>' * 72000)
            z.writestr('[Content_Types].xml', '<Types/>')
        return 'sample.docx', stream.getvalue()

    def chunk(kind, data):
        return (struct.pack('>I', len(data)) + kind + data +
                struct.pack('>I', zlib.crc32(kind + data)))

    rows = b''.join(b'\0' + bytes((x + y) % 256 for x in range(1024)
                                  for _ in range(3)) for y in range(1024))
    return 'sample.png', (b'\x89PNG\r\n\x1a\n' +
                          chunk(b'IHDR', struct.pack('>IIBBBBB', 1024, 1024,
                                                    8, 2, 0, 0, 0)) +
                          chunk(b'IDAT', zlib.compress(rows)) +
                          chunk(b'IEND', b''))


def peak_rss():
    if resource is None:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / 1024 if sys.platform == 'darwin' else peak


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=('log', 'binary', 'zip', 'png'))
    parser.add_argument('level', type=int, choices=range(23))
    args = parser.parse_args()
    filename, payload = sample(args.kind)
    with tempfile.TemporaryDirectory() as tmp:
        env = Environment(os.path.join(tmp, 'env'), create=True)
        try:
            page = WikiPage(env, 'Benchmark')
            page.text = 'test'
            page.save('tester', 'fixture')
            env.config.set('attachment', 'compression_enabled',
                           'true' if args.level else 'false')
            if args.level:
                env.config.set('attachment', 'compression_level',
                               str(args.level))
            db = os.path.join(env.path, 'db', 'trac.db')
            db_before = os.stat(db).st_size
            rss_before = peak_rss()
            start = time.perf_counter()
            attachment = Attachment(env, 'wiki', 'Benchmark')
            attachment.insert(filename, io.BytesIO(payload), len(payload))
            save_ms = (time.perf_counter() - start) * 1000
            st = os.stat(attachment.path)
            start = time.perf_counter()
            digest = hashlib.sha256()
            with attachment.open() as stream:
                while data := stream.read(128 * 1024):
                    digest.update(data)
            read_ms = (time.perf_counter() - start) * 1000
            if digest.hexdigest() != hashlib.sha256(payload).hexdigest():
                raise RuntimeError('Attachment benchmark checksum mismatch')
            print(json.dumps(dict(
                kind=args.kind, level=args.level, logical=len(payload),
                stored=st.st_size,
                allocated=st.st_blocks * 512 if hasattr(st, 'st_blocks') else None,
                db_growth=os.stat(db).st_size - db_before,
                compressed=attachment._stored is not None,
                save_ms=round(save_ms, 1), read_ms=round(read_ms, 1),
                peak_rss_kib=peak_rss(), rss_before_kib=rss_before)))
        finally:
            env.shutdown()


if __name__ == '__main__':
    main()
