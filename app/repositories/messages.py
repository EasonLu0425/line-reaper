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


def find_unclassified(conn: sqlite3.Connection, room_id: Optional[str] = None) -> list[sqlite3.Row]:
    """Return messages not yet processed by an alerting-scan batch
    classification (`classified_at IS NULL`), ordered by ts ascending
    (oldest first).

    Used by app.services.alerting.scan_and_alert instead of a fixed time
    window: a window has to be tuned to match the cron interval exactly (too
    wide re-classifies the same messages repeatedly, too narrow silently
    skips messages if a scan runs late); querying by "not yet classified"
    is correct regardless of timing. Oldest-first ordering lets a caller cap
    each room's per-scan batch to the oldest N so a long backlog (e.g. after
    an extended outage) drains gradually across scans instead of flooding a
    single LLM call -- see `mark_classified` below.
    """
    if room_id is None:
        cursor = conn.execute(
            "SELECT * FROM messages WHERE classified_at IS NULL ORDER BY ts ASC"
        )
    else:
        cursor = conn.execute(
            "SELECT * FROM messages WHERE room_id = :room_id AND classified_at IS NULL ORDER BY ts ASC",
            {"room_id": room_id},
        )
    return cursor.fetchall()


def mark_classified(conn: sqlite3.Connection, message_ids: list[int], classified_at: int) -> None:
    """Mark `message_ids` as classified as of `classified_at` (epoch ms) so
    a later `find_unclassified` call no longer returns them. No-ops on an
    empty list.
    """
    if not message_ids:
        return
    placeholders = ",".join("?" for _ in message_ids)
    conn.execute(
        f"UPDATE messages SET classified_at = ? WHERE id IN ({placeholders})",
        [classified_at, *message_ids],
    )
    conn.commit()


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
