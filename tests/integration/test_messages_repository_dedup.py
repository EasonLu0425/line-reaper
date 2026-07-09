"""Integration tests for app.repositories.messages.insert_message dedup.

Added per code review: LINE webhooks are at-least-once delivery, so
insert_message must be idempotent on `line_message_id` to avoid double-
counting the same message in daily summaries / alerting scans on redelivery.
"""

import pytest

from app.db.engine import get_connection, init_schema
from app.repositories import messages, rooms


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "test.db"
    connection = get_connection(str(db_path))
    init_schema(connection)
    rooms.upsert_room(connection, room_id="G1", name="Team A", room_type="group", added_at=1000)
    yield connection
    connection.close()


class TestInsertMessageDedup:
    def test_same_line_message_id_returns_existing_row_id(self, conn):
        first_id = messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice",
            ts=1000, type_="text", text="hello", raw_json="{}",
            line_message_id="M1",
        )
        second_id = messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice",
            ts=1000, type_="text", text="hello", raw_json="{}",
            line_message_id="M1",
        )

        assert first_id == second_id

        count = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE line_message_id = 'M1'"
        ).fetchone()[0]
        assert count == 1

    def test_different_line_message_ids_create_separate_rows(self, conn):
        first_id = messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice",
            ts=1000, type_="text", text="hello", raw_json="{}",
            line_message_id="M1",
        )
        second_id = messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice",
            ts=2000, type_="text", text="world", raw_json="{}",
            line_message_id="M2",
        )

        assert first_id != second_id

        count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        assert count == 2

    def test_no_line_message_id_defaults_to_none_and_is_not_deduped(self, conn):
        first_id = messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice",
            ts=1000, type_="text", text="hello", raw_json="{}",
        )
        second_id = messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice",
            ts=2000, type_="text", text="hello again", raw_json="{}",
        )

        assert first_id != second_id
