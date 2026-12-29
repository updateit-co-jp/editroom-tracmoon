Trac offline install bundle
===========================

This bundle holds the Trac wheel and every runtime dependency wheel, pinned to
the versions in the project's uv.lock.  Installing from it needs no package
index (PyPI), so the dependency versions are identical on every machine.

Target: Linux with standard CPython 3.14 (not 3.14t), built with libzstd
support for the standard-library compression.zstd module. Python and its
optional modules are not supplied by the dependency wheels.
The full bundle supports glibc 2.17 or newer on x86_64 and glibc 2.28 or
newer on aarch64. musl-based distributions are not supported.

Contents
--------
wheels/                  Trac and all dependency wheels
THIRD-PARTY-NOTICES.txt  bundled packages and their declared licenses
THIRD-PARTY-LICENSES/    license files taken from each wheel
SHA256SUMS               checksums of every file in this bundle

Included extras: babel, pygments, markdown, rest, textile, mysql and
psycopg2-binary (PostgreSQL driver). The bundle also includes passlib and
bcrypt for Basic authentication with a bcrypt htpasswd file. Trac requires
pytz for named time zones such as Asia/Tokyo, even without any extras.

Install (uv)
------------
Prepare uv (https://docs.astral.sh/uv/) and CPython 3.14 before going
offline; neither is bundled. Use an absolute interpreter path for
--python if more than one Python installation is present.

    unzip trac-bundle-<version>-linux-cp314.zip
    cd trac-bundle-<version>
    uv venv --offline --no-python-downloads --python 3.14 /opt/trac/venv
    /opt/trac/venv/bin/python -I -c "from compression import zstd; assert zstd.decompress(zstd.compress(b'trac')) == b'trac'"
    uv pip install --offline --no-cache --no-index --find-links ./wheels \
        --python /opt/trac/venv \
        "trac[babel,pygments,markdown,rest,textile,mysql,psycopg2-binary]" \
        passlib 'bcrypt<4.1.0'

These commands avoid network access and install from ./wheels without using
uv's package cache. For an existing Trac installation, choose a fresh virtual
environment so earlier packages cannot affect dependency selection. Drop the
extras you do not need; core dependencies are still installed. Keep passlib
and bcrypt if using `tracd --basic-auth` with a bcrypt htpasswd file.

Verify and run
--------------
    /opt/trac/venv/bin/tracd --version
    /opt/trac/venv/bin/trac-admin /srv/trac/env initenv

Point the systemd unit's ExecStart at /opt/trac/venv/bin/tracd (or at the
WSGI server inside the same virtualenv), then:

    systemctl daemon-reload
    systemctl restart <your-trac-unit>

To check the bundle was not damaged in transit, run this in the extracted
directory (GNU coreutils):

    sha256sum --check SHA256SUMS

Trac is licensed under the modified BSD license.
Copyright (C) 2003-2026 Edgewall Software.
Copyright (c) 2026 update it, Inc.
All rights reserved.
