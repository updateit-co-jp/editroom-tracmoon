# Copyright (c) 2026 update it, Inc. All rights reserved.
#
# This program and the accompanying materials are made available under the
# terms of the Modified BSD License which accompanies this distribution in
# COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.

"""Smoke-test attachment storage from an installed wheel, outside the checkout."""

from importlib.metadata import metadata
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from packaging.specifiers import SpecifierSet

from trac.attachment import Attachment
from trac.env import Environment


def main():
    versions = SpecifierSet(metadata('Trac')['Requires-Python'])
    if '3.13' in versions or '3.14' not in versions:
        raise RuntimeError('Incorrect Requires-Python: %s' % versions)
    payload = b'Repeated line in a text attachment.\n' * 8000
    with TemporaryDirectory() as tmpdir:
        path = str(Path(tmpdir) / 'project')
        env = Environment(path, create=True)
        try:
            attachment = Attachment(env, 'wiki', 'WikiStart')
            attachment.author = 'wheel-test'
            attachment.description = 'Installed wheel zstd round trip'
            with BytesIO(payload) as stream:
                attachment.insert('sample.txt', stream, len(payload))
            # Use the real default write path, not a direct zstd library call.
            # All content files generated in this fresh environment combined
            # should take less than the logical size of the compressible input.
            stored = sum(f.stat().st_size for f in
                         (Path(path) / 'files').rglob('*') if f.is_file())
            if not 0 < stored < len(payload):
                raise RuntimeError('Installed wheel did not reduce stored bytes: '
                                   '%d of %d' % (stored, len(payload)))
        finally:
            env.shutdown()

        env = Environment(path)
        try:
            attachment = Attachment(env, 'wiki', 'WikiStart', 'sample.txt')
            with attachment.open() as stream:
                if attachment.size != len(payload) or stream.read() != payload:
                    raise RuntimeError('Attachment changed after storage')
        finally:
            env.shutdown()
    print('attachment storage OK: %d logical bytes, %d stored bytes'
          % (len(payload), stored))


if __name__ == '__main__':
    main()
