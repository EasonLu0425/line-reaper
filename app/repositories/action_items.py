"""Action item repository -- data access + status machine."""

from __future__ import annotations

import sqlite3
from typing import Optional


def create_action_item(
    conn: sqlite3.Connection,
    message_id: int,
    room_id: str,
    description: str,
    detected_at: int,
) -> Optional[int]:
    """Insert a new action item.

    Returns the new row id, or None if `message_id` already has one
    (uq_action_items_msg uniqueness constraint) -- caller decides interface,
    documented here as returning None rather than raising IntegrityError.
    """
    try:
        cursor = conn.execute(
            """
            INSERT INTO action_items (message_id, room_id, description, status, detected_at)
            VALUES (:message_id, :room_id, :description, 'open', :detected_at)
            """,
            {
                "message_id": message_id,
                "room_id": room_id,
                "description": description,
                "detected_at": detected_at,
            },
        )
        conn.commit()
        return int(cursor.lastrowid)
    except sqlite3.IntegrityError:
        conn.rollback()
        return None


_VALID_TRANSITIONS = {
    ("open", "notified"),
    ("notified", "resolved"),
}


def transition(
    conn: sqlite3.Connection, action_item_id: int, from_status: str, to_status: str
) -> bool:
    """Conditionally transition status using `WHERE status = :from_status`.

    Only the (open -> notified) and (notified -> resolved) transitions are
    permitted by the state machine; skipping stages or reversing a
    transition is rejected regardless of the row's current status.

    Returns True if a row was actually updated, False otherwise (no-op),
    including when called a second time concurrently on an already-transitioned row.
    """
    if (from_status, to_status) not in _VALID_TRANSITIONS:
        return False

    # Every entry in _VALID_TRANSITIONS targets "notified" or "resolved",
    # both of which have a corresponding timestamp column on the table.
    timestamp_column = {"notified": "notified_at", "resolved": "resolved_at"}[to_status]

    query = f"""
        UPDATE action_items
        SET status = :to_status, {timestamp_column} = strftime('%s', 'now') * 1000
        WHERE id = :action_item_id AND status = :from_status
    """

    cursor = conn.execute(
        query,
        {
            "action_item_id": action_item_id,
            "from_status": from_status,
            "to_status": to_status,
        },
    )
    conn.commit()
    return cursor.rowcount > 0


def get(conn: sqlite3.Connection, action_item_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM action_items WHERE id = ?", (action_item_id,)
    ).fetchone()


def find_by_status(conn: sqlite3.Connection, status: str) -> list[sqlite3.Row]:
    """Return all action items currently in `status`.

    Used by the alerting scan to retry notifying items that were created
    but never successfully transitioned to "notified" (e.g. because the
    LINE push failed on a previous run).
    """
    return conn.execute(
        "SELECT * FROM action_items WHERE status = ? ORDER BY detected_at ASC", (status,)
    ).fetchall()
