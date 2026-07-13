"""SQLite connection management (WAL mode) and schema application.

Infrastructure plumbing (not business logic) -- implemented for real so
repository/integration tests have a working database fixture to run
against. The repository *logic* itself remains stubbed.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_PATH = Path(__file__).parent / "schema.sql"


def get_connection(db_path: str) -> sqlite3.Connection:
    """Open a SQLite connection configured for WAL mode with FK enforcement.

    Schema is applied eagerly (DDL is idempotent -- `CREATE TABLE IF NOT
    EXISTS`) so every entry point (webhook, jobs, tests) gets a ready-to-use
    connection without each caller needing to remember to call
    `init_schema` separately.
    """
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection, schema_path: Path = SCHEMA_PATH) -> None:
    """Apply the DDL in schema.sql to the given connection, then apply any
    incremental column additions to already-existing tables.

    `CREATE TABLE IF NOT EXISTS` (used throughout schema.sql) is a no-op on
    a table that already exists, so it cannot backfill a new column onto a
    pre-existing database -- SQLite also has no `ALTER TABLE ... ADD COLUMN
    IF NOT EXISTS` form, so that case is handled explicitly here instead.
    """
    conn.executescript(schema_path.read_text())
    _ensure_column(conn, table="messages", column="classified_at", column_type="INTEGER")
    # Must run after the classified_at backfill above -- see the comment in
    # schema.sql next to where this index used to live.
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_messages_unclassified "
        "ON messages(classified_at) WHERE classified_at IS NULL"
    )
    conn.commit()


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, column_type: str) -> None:
    """Add `column` to `table` if it doesn't already exist.

    `table`/`column`/`column_type` are always internal literals passed by
    `init_schema` above, never external/user input, so building the DDL
    string directly (rather than via parameter binding, which SQLite does
    not support for identifiers or DDL) carries no injection risk here.
    """
    existing_columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing_columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")
