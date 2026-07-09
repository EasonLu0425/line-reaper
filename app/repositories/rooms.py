"""Room repository -- data access."""

from __future__ import annotations

import sqlite3
from typing import Optional


def upsert_room(
    conn: sqlite3.Connection,
    room_id: str,
    name: Optional[str],
    room_type: str,
    added_at: int,
) -> None:
    """Insert the room if new, otherwise leave existing row untouched (idempotent)."""
    conn.execute(
        """
        INSERT INTO rooms (room_id, name, type, added_at, active)
        VALUES (:room_id, :name, :type, :added_at, 1)
        ON CONFLICT (room_id) DO NOTHING
        """,
        {"room_id": room_id, "name": name, "type": room_type, "added_at": added_at},
    )
    conn.commit()


def get_room(conn: sqlite3.Connection, room_id: str) -> Optional[sqlite3.Row]:
    row = conn.execute("SELECT * FROM rooms WHERE room_id = ?", (room_id,)).fetchone()
    return row


def set_active(conn: sqlite3.Connection, room_id: str, active: bool) -> None:
    conn.execute(
        "UPDATE rooms SET active = ? WHERE room_id = ?", (1 if active else 0, room_id)
    )
    conn.commit()


def list_active_room_ids(conn: sqlite3.Connection) -> list[str]:
    """Return room_ids for all rooms currently marked active -- used by the
    daily summary job to discover which rooms to summarize when no explicit
    `--rooms` filter is given.
    """
    rows = conn.execute("SELECT room_id FROM rooms WHERE active = 1").fetchall()
    return [row["room_id"] for row in rows]
