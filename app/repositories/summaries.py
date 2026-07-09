"""Summary repository -- data access."""

from __future__ import annotations

import sqlite3


def create_summary(
    conn: sqlite3.Connection,
    room_id: str,
    period_start: int,
    period_end: int,
    summary_text: str,
    generated_at: int,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO summaries (room_id, period_start, period_end, summary_text, generated_at)
        VALUES (:room_id, :period_start, :period_end, :summary_text, :generated_at)
        """,
        {
            "room_id": room_id,
            "period_start": period_start,
            "period_end": period_end,
            "summary_text": summary_text,
            "generated_at": generated_at,
        },
    )
    conn.commit()
    return int(cursor.lastrowid)


def find_by_room(conn: sqlite3.Connection, room_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM summaries WHERE room_id = ? ORDER BY period_start ASC", (room_id,)
    ).fetchall()
