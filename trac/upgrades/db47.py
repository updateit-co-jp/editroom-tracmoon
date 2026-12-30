# -*- coding: utf-8 -*-
#
# Copyright (c) 2026 update it, Inc. All rights reserved.
# Licensed under the Modified BSD License (see COPYING).

from trac import db_default
from trac.core import TracError
from trac.db.api import DatabaseManager
from trac.db.mysql_backend import MySQLConnector
from trac.util.translation import _


def do_upgrade(env, version, cursor):
    """Add compressed attachment metadata without changing legacy files."""
    table = next(t for t in db_default.schema
                 if t.name == 'attachment_storage')
    manager = DatabaseManager(env)
    connector = manager.get_connector()[0]
    if not isinstance(connector, MySQLConnector) or not manager.has_table(table):
        manager.create_tables([table])
        return

    # MySQL commits CREATE TABLE and CREATE INDEX separately from the
    # database_version update. A stopped upgrade can leave either prefix.
    # Never drop or unconditionally adopt an existing table.
    cursor.execute("SELECT 1 FROM attachment_storage LIMIT 1")
    if cursor.fetchone():
        raise TracError(_("Unexpected rows in attachment_storage before "
                          "database version 47; inspect the backup."))
    cursor.execute("SHOW CREATE TABLE attachment_storage")
    actual = cursor.fetchone()[1]
    ddl = list(connector.to_sql(table))
    # A connection-private shadow with the same name lets the server
    # canonicalize column types, defaults, index prefixes and collation.
    # DROP TEMPORARY cannot remove the real table, including on failure.
    cursor.execute(ddl[0].replace("CREATE TABLE", "CREATE TEMPORARY TABLE", 1))
    try:
        for completed in range(1, len(ddl) + 1):
            cursor.execute("SHOW CREATE TABLE attachment_storage")
            expected = cursor.fetchone()[1].replace(
                "CREATE TEMPORARY TABLE", "CREATE TABLE", 1)
            if actual == expected:
                break
            if completed < len(ddl):
                cursor.execute(ddl[completed])
        else:
            raise TracError(_("Unexpected attachment_storage schema before "
                              "database version 47; inspect the backup."))
    finally:
        cursor.execute("DROP TEMPORARY TABLE attachment_storage")
    for statement in ddl[completed:]:
        cursor.execute(statement)
