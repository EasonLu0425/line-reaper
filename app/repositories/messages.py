"""Message repository -- data access."""

from __future__ import annotations

import sqlite3
from typing import Optional


def insert_message(
    conn: sqlite3.Connection,
    room_id: str,
    user_id: Optional[str],
    user_name: Optional[str],
    ts: int,
    type_: str,
    text: Optional[str],
    raw_json: str,
    line_message_id: Optional[str] = None,
) -> int:
    """Insert a message row, return its new id.

    Idempotent when `line_message_id` is provided: LINE webhooks are
    at-least-once delivery, so a redelivered message would otherwise create
    a duplicate row. If a message with the same `line_message_id` already
    exists, that existing row's id is returned instead of inserting again.
    """
    if line_message_id is not None:
        existing = conn.execute(
            "SELECT id FROM messages WHERE line_message_id = ?", (line_message_id,)
        ).fetchone()
        if existing is not None:
            return int(existing["id"])

    cursor = conn.execute(
        """
        INSERT INTO messages (room_id, user_id, user_name, ts, type, text, raw_json, line_message_id)
        VALUES (:room_id, :user_id, :user_name, :ts, :type_, :text, :raw_json, :line_message_id)
        """,
        {
            "room_id": room_id,
            "user_id": user_id,
            "user_name": user_name,
            "ts": ts,
            "type_": type_,
            "text": text,
            "raw_json": raw_json,
            "line_message_id": line_message_id,
        },
    )
    conn.commit()
    return int(cursor.lastrowid)


def find_by_room_in_window(
    conn: sqlite3.Connection, room_id: Optional[str], start: int, end: int
) -> list[sqlite3.Row]:
    """Return messages with `start <= ts <= end`, ordered by ts.

    When `room_id` is None, the room filter is dropped and messages across
    *all* rooms in the window are returned -- used by the alerting scan,
    which operates globally rather than per-room.
    """
    if room_id is None:
        cursor = conn.execute(
            """
            SELECT * FROM messages
            WHERE ts >= :start AND ts <= :end
            ORDER BY ts ASC
            """,
            {"start": start, "end": end},
        )
    else:
        cursor = conn.execute(
            """
            SELECT * FROM messages
            WHERE room_id = :room_id AND ts >= :start AND ts <= :end
            ORDER BY ts ASC
            """,
            {"room_id": room_id, "start": start, "end": end},
        )
    return cursor.fetchall()
