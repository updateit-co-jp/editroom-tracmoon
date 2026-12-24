# Copyright (c) 2026 update it, Inc. All rights reserved.
#
# This program and the accompanying materials are made available under the
# terms of the Modified BSD License which accompanies this distribution in
# COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.

"""Check that an installed Trac honors a named `[trac] default_timezone`.

Run with the Python of the virtual environment to check:

    /path/to/venv/bin/python -I contrib/check-named-timezone.py

A time entered without an offset must be read in the configured time zone,
not in the local time zone of the server, and stored as the matching UTC time.
"""

import os
import tempfile
import time
from types import SimpleNamespace

# A server time zone other than the configured one reveals the fallback.
os.environ['TZ'] = 'UTC'
time.tzset()

from trac.env import Environment
from trac.ticket.model import Version
from trac.util.datefmt import parse_date
from trac.web.main import RequestDispatcher


def main():
    with tempfile.TemporaryDirectory() as tmpdir:
        env = Environment(os.path.join(tmpdir, 'env'), create=True, options=[
            ('trac', 'database', 'sqlite:db/trac.db'),
            ('trac', 'default_timezone', 'Asia/Tokyo'),
        ])
        try:
            tz = RequestDispatcher(env)._get_timezone(
                SimpleNamespace(session={}))
            version = Version(env)
            version.name = 'timezone-check'
            version.time = parse_date('2026-02-14T03:04:58', tz)
            version.insert()
            stored = Version(env, version.name).time.isoformat()
        finally:
            env.shutdown()
    expected = '2026-02-13T18:04:58+00:00'
    if stored != expected:
        raise SystemExit('Asia/Tokyo is not honored: stored %s, expected %s'
                         % (stored, expected))
    print('timezone OK: Asia/Tokyo input is stored as', stored)


if __name__ == '__main__':
    main()
