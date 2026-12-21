# -*- coding: utf-8 -*-
#
# Copyright (c) 2026 update it, Inc. All rights reserved.
#
# This program and the accompanying materials are made available under the
# terms of the Modified BSD License which accompanies this distribution in
# COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.

from hashlib import sha256


def do_upgrade(env, version, cursor):
    """Hash authentication cookies while preserving existing sessions."""
    # The upgrade must not log the original bearer tokens as SQL arguments.
    cursor.log = None
    cursor.execute("SELECT DISTINCT cookie FROM auth_cookie")
    for cookie, in cursor.fetchall():
        cookie_hash = sha256(cookie.encode('utf-8')).hexdigest()
        cursor.execute("UPDATE auth_cookie SET cookie=%s WHERE cookie=%s",
                       (cookie_hash, cookie))
