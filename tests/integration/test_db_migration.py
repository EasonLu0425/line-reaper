"""Integration test for app.db.engine's incremental-column migration guard.

`CREATE TABLE IF NOT EXISTS` is a no-op on a table that already exists, so
adding `messages.classified_at` to schema.sql alone would not backfill it
onto a database created before that column existed -- this covers the
`_ensure_column` guard in `init_schema` that handles that case via
`ALTER TABLE ... ADD COLUMN`.
"""

import sqlite3

from app.db.engine import get_connection


def test_init_schema_backfills_classified_at_onto_pre_existing_db(tmp_path):
    db_path = str(tmp_path / "old.db")

    # Simulate a database created before `messages.classified_at` existed --
    # a bare sqlite3.connect (not get_connection) so init_schema is not
    # triggered yet.
    raw_conn = sqlite3.connect(db_path)
    raw_conn.execute(
        """
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id TEXT NOT NULL,
            user_id TEXT,
            user_name TEXT,
            ts INTEGER NOT NULL,
            type TEXT NOT NULL,
            text TEXT,
            raw_json TEXT NOT NULL,
            line_message_id TEXT
        )
        """
    )
    raw_conn.commit()
    raw_conn.close()

    conn = get_connection(db_path)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(messages)")}
    conn.close()

    assert "classified_at" in columns


def test_init_schema_is_idempotent_when_column_already_exists(tmp_path):
    """Calling get_connection twice against the same DB must not raise
    (e.g. from a duplicate-column ALTER TABLE) once the column is present.
    """
    db_path = str(tmp_path / "new.db")

    get_connection(db_path).close()
    conn = get_connection(db_path)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(messages)")}
    conn.close()

    assert "classified_at" in columns
