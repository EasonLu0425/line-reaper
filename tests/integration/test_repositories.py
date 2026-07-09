"""Integration tests for app.repositories against a real temp SQLite DB.

RED phase -- expected to FAIL because rooms.py / messages.py are stubs.
"""

import pytest

from app.db.engine import get_connection, init_schema
from app.repositories import messages, rooms


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "test.db"
    connection = get_connection(str(db_path))
    init_schema(connection)
    yield connection
    connection.close()


class TestRoomsRepository:
    def test_upsert_room_creates_new_room(self, conn):
        rooms.upsert_room(conn, room_id="G1", name="Team A", room_type="group", added_at=1000)

        room = rooms.get_room(conn, "G1")
        assert room is not None
        assert room["room_id"] == "G1"
        assert room["active"] == 1

    def test_upsert_room_is_idempotent(self, conn):
        rooms.upsert_room(conn, room_id="G1", name="Team A", room_type="group", added_at=1000)
        rooms.upsert_room(conn, room_id="G1", name="Team A Renamed", room_type="group", added_at=1000)

        count = conn.execute("SELECT COUNT(*) FROM rooms WHERE room_id = 'G1'").fetchone()[0]
        assert count == 1

    def test_set_active_updates_flag(self, conn):
        rooms.upsert_room(conn, room_id="G1", name="Team A", room_type="group", added_at=1000)

        rooms.set_active(conn, "G1", False)

        room = rooms.get_room(conn, "G1")
        assert room["active"] == 0


class TestMessagesRepository:
    def test_insert_message_and_find_in_window(self, conn):
        rooms.upsert_room(conn, room_id="G1", name="Team A", room_type="group", added_at=1000)

        messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice", ts=1000, type_="text", text="msg1", raw_json="{}"
        )
        messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice", ts=2000, type_="text", text="msg2", raw_json="{}"
        )
        messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice", ts=3000, type_="text", text="msg3", raw_json="{}"
        )

        result = messages.find_by_room_in_window(conn, "G1", start=1000, end=2000)

        texts = [row["text"] for row in result]
        assert texts == ["msg1", "msg2"]

    def test_find_by_room_in_window_excludes_outside_range(self, conn):
        rooms.upsert_room(conn, room_id="G1", name="Team A", room_type="group", added_at=1000)
        messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice", ts=500, type_="text", text="before", raw_json="{}"
        )
        messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice", ts=4000, type_="text", text="after", raw_json="{}"
        )

        result = messages.find_by_room_in_window(conn, "G1", start=1000, end=3000)

        assert result == []

    def test_find_by_room_in_window_boundary_inclusive(self, conn):
        rooms.upsert_room(conn, room_id="G1", name="Team A", room_type="group", added_at=1000)
        messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice", ts=1000, type_="text", text="at_start", raw_json="{}"
        )
        messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice", ts=2000, type_="text", text="at_end", raw_json="{}"
        )

        result = messages.find_by_room_in_window(conn, "G1", start=1000, end=2000)

        texts = [row["text"] for row in result]
        assert "at_start" in texts
        assert "at_end" in texts
