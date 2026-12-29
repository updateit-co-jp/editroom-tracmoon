# -*- coding: utf-8 -*-
#
# Copyright (c) 2026 update it, Inc. All rights reserved.
# Licensed under the Modified BSD License (see COPYING).

from trac import db_default
from trac.db.api import DatabaseManager


def do_upgrade(env, version, cursor):
    """Add compressed attachment metadata without changing legacy files."""
    table = next(t for t in db_default.schema
                 if t.name == 'attachment_storage')
    DatabaseManager(env).create_tables([table])
