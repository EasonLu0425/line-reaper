"""Manager profile repository -- data access."""

from __future__ import annotations

import sqlite3
from typing import Optional


def upsert_manager_profile(
    conn: sqlite3.Connection,
    line_user_id: str,
    display_name: Optional[str],
    registered_at: int,
) -> None:
    conn.execute(
        """
        INSERT INTO manager_profile (line_user_id, display_name, registered_at)
        VALUES (:line_user_id, :display_name, :registered_at)
        ON CONFLICT (line_user_id) DO UPDATE SET display_name = excluded.display_name
        """,
        {
            "line_user_id": line_user_id,
            "display_name": display_name,
            "registered_at": registered_at,
        },
    )
    conn.commit()


def get_manager_profile(conn: sqlite3.Connection, line_user_id: str) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM manager_profile WHERE line_user_id = ?", (line_user_id,)
    ).fetchone()


def list_managers(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return all registered manager profiles, most recently registered first.

    Used by jobs/run_alert_scan to resolve which LINE user id to push
    action-item alerts to.
    """
    return conn.execute(
        "SELECT * FROM manager_profile ORDER BY registered_at DESC"
    ).fetchall()
