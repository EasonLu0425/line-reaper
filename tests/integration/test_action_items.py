"""Integration tests for the action_items uniqueness constraint + status machine.

RED phase -- expected to FAIL because repositories/action_items.py is a stub.
"""

import pytest

from app.db.engine import get_connection, init_schema
from app.repositories import action_items, messages, rooms


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "test.db"
    connection = get_connection(str(db_path))
    init_schema(connection)
    rooms.upsert_room(connection, room_id="G1", name="Team A", room_type="group", added_at=1000)
    yield connection
    connection.close()


@pytest.fixture
def message_id(conn):
    return messages.insert_message(
        conn, room_id="G1", user_id="U1", user_name="Alice", ts=1000, type_="text",
        text="please fix this", raw_json="{}",
    )


class TestActionItemUniqueness:
    def test_duplicate_message_id_does_not_create_second_action_item(self, conn, message_id):
        first_id = action_items.create_action_item(
            conn, message_id=message_id, room_id="G1", description="fix bug", detected_at=1000
        )
        second_id = action_items.create_action_item(
            conn, message_id=message_id, room_id="G1", description="fix bug again", detected_at=2000
        )

        assert first_id is not None
        assert second_id is None

        count = conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE message_id = ?", (message_id,)
        ).fetchone()[0]
        assert count == 1


class TestActionItemStateMachine:
    def test_transition_open_to_notified_succeeds(self, conn, message_id):
        action_item_id = action_items.create_action_item(
            conn, message_id=message_id, room_id="G1", description="fix bug", detected_at=1000
        )

        result = action_items.transition(conn, action_item_id, from_status="open", to_status="notified")

        assert result is True
        item = action_items.get(conn, action_item_id)
        assert item["status"] == "notified"

    def test_transition_cannot_skip_to_resolved(self, conn, message_id):
        action_item_id = action_items.create_action_item(
            conn, message_id=message_id, room_id="G1", description="fix bug", detected_at=1000
        )

        result = action_items.transition(conn, action_item_id, from_status="open", to_status="resolved")

        assert result is False
        item = action_items.get(conn, action_item_id)
        assert item["status"] == "open"

    def test_transition_cannot_reverse_from_notified_to_open(self, conn, message_id):
        action_item_id = action_items.create_action_item(
            conn, message_id=message_id, room_id="G1", description="fix bug", detected_at=1000
        )
        action_items.transition(conn, action_item_id, from_status="open", to_status="notified")

        result = action_items.transition(conn, action_item_id, from_status="notified", to_status="open")

        assert result is False

    def test_concurrent_transition_second_call_is_noop(self, conn, message_id):
        action_item_id = action_items.create_action_item(
            conn, message_id=message_id, room_id="G1", description="fix bug", detected_at=1000
        )

        first = action_items.transition(conn, action_item_id, from_status="open", to_status="notified")
        second = action_items.transition(conn, action_item_id, from_status="open", to_status="notified")

        assert first is True
        assert second is False
