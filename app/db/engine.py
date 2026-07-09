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
    """Apply the DDL in schema.sql to the given connection."""
    conn.executescript(schema_path.read_text())
    conn.commit()
