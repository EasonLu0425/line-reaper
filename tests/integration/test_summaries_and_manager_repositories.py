"""Integration tests for app.repositories.summaries and app.repositories.manager.

Added to close a coverage gap: these repositories are exercised indirectly
by services/jobs, but had no direct repository-level tests (unlike rooms.py
and messages.py, which are covered by tests/integration/test_repositories.py).
"""

import pytest

from app.db.engine import get_connection, init_schema
from app.repositories import manager, rooms, summaries


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "test.db"
    connection = get_connection(str(db_path))
    init_schema(connection)
    rooms.upsert_room(connection, room_id="G1", name="Team A", room_type="group", added_at=1000)
    yield connection
    connection.close()


class TestSummariesRepository:
    def test_create_summary_and_find_by_room(self, conn):
        summary_id = summaries.create_summary(
            conn,
            room_id="G1",
            period_start=1000,
            period_end=2000,
            summary_text="Team discussed the release plan.",
            generated_at=3000,
        )

        assert summary_id is not None

        result = summaries.find_by_room(conn, "G1")

        assert len(result) == 1
        assert result[0]["summary_text"] == "Team discussed the release plan."
        assert result[0]["period_start"] == 1000

    def test_find_by_room_returns_empty_for_unknown_room(self, conn):
        result = summaries.find_by_room(conn, "unknown-room")

        assert result == []

    def test_find_by_room_orders_by_period_start(self, conn):
        summaries.create_summary(
            conn, room_id="G1", period_start=5000, period_end=6000,
            summary_text="second", generated_at=6000,
        )
        summaries.create_summary(
            conn, room_id="G1", period_start=1000, period_end=2000,
            summary_text="first", generated_at=2000,
        )

        result = summaries.find_by_room(conn, "G1")

        assert [row["summary_text"] for row in result] == ["first", "second"]


class TestManagerRepository:
    def test_upsert_manager_profile_creates_new_profile(self, conn):
        manager.upsert_manager_profile(
            conn, line_user_id="U1", display_name="Alice", registered_at=1000
        )

        profile = manager.get_manager_profile(conn, "U1")

        assert profile is not None
        assert profile["display_name"] == "Alice"

    def test_upsert_manager_profile_is_idempotent_and_updates_name(self, conn):
        manager.upsert_manager_profile(
            conn, line_user_id="U1", display_name="Alice", registered_at=1000
        )
        manager.upsert_manager_profile(
            conn, line_user_id="U1", display_name="Alice Renamed", registered_at=1000
        )

        count = conn.execute(
            "SELECT COUNT(*) FROM manager_profile WHERE line_user_id = 'U1'"
        ).fetchone()[0]
        assert count == 1

        profile = manager.get_manager_profile(conn, "U1")
        assert profile["display_name"] == "Alice Renamed"

    def test_get_manager_profile_returns_none_for_unknown_user(self, conn):
        profile = manager.get_manager_profile(conn, "unknown-user")

        assert profile is None

    def test_list_managers_returns_most_recently_registered_first(self, conn):
        manager.upsert_manager_profile(conn, line_user_id="U1", display_name="Alice", registered_at=1000)
        manager.upsert_manager_profile(conn, line_user_id="U2", display_name="Bob", registered_at=2000)

        result = manager.list_managers(conn)

        assert [row["line_user_id"] for row in result] == ["U2", "U1"]

    def test_list_managers_returns_empty_list_when_none_registered(self, conn):
        result = manager.list_managers(conn)

        assert result == []
