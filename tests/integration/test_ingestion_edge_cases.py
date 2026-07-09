"""Integration tests for app.services.ingestion.handle against a real DB.

Added per code review to cover two gaps:
1. A 1:1 (user-source) message event has no groupId/roomId at all; it must
   be bucketed into a synthetic per-user room instead of crashing on the
   `messages.room_id NOT NULL` FK.
2. Redelivered messages (same `line_message_id`) must not create duplicate
   rows (LINE webhooks are at-least-once delivery).
"""

import pytest

from app.db.engine import get_connection, init_schema
from app.models.domain import DomainEvent, DomainEventType
from app.services import ingestion


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "test.db"
    connection = get_connection(str(db_path))
    init_schema(connection)
    yield connection
    connection.close()


class TestDirectMessageIngestion:
    def test_one_on_one_message_event_is_bucketed_into_synthetic_user_room(self, conn):
        event = DomainEvent(
            type=DomainEventType.MESSAGE,
            room_id=None,
            room_type="user",
            user_id="U999",
            user_name="Boss",
            ts=1000,
            message_type="text",
            text="private question",
            line_message_id="M-DM-1",
        )

        ingestion.handle(conn, event)

        room = conn.execute("SELECT * FROM rooms WHERE room_id = 'user:U999'").fetchone()
        assert room is not None

        message = conn.execute(
            "SELECT * FROM messages WHERE room_id = 'user:U999'"
        ).fetchone()
        assert message is not None
        assert message["text"] == "private question"

    def test_message_event_with_neither_room_id_nor_user_id_is_dropped_without_raising(self, conn):
        event = DomainEvent(
            type=DomainEventType.MESSAGE,
            room_id=None,
            user_id=None,
            ts=1000,
            message_type="text",
            text="orphan message",
        )

        # Must not raise (e.g. sqlite3.IntegrityError from a NULL room_id FK).
        ingestion.handle(conn, event)

        count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        assert count == 0


class TestMessageDedupOnRedelivery:
    def test_redelivered_message_event_does_not_create_duplicate_row(self, conn):
        event = DomainEvent(
            type=DomainEventType.MESSAGE,
            room_id="G1",
            room_type="group",
            user_id="U1",
            user_name="Alice",
            ts=1000,
            message_type="text",
            text="hello",
            line_message_id="M-DUP-1",
        )

        # LINE at-least-once delivery: the same event arrives twice.
        ingestion.handle(conn, event)
        ingestion.handle(conn, event)

        count = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE line_message_id = 'M-DUP-1'"
        ).fetchone()[0]
        assert count == 1

    def test_messages_without_line_message_id_are_never_deduped(self, conn):
        event = DomainEvent(
            type=DomainEventType.MESSAGE,
            room_id="G1",
            room_type="group",
            user_id="U1",
            user_name="Alice",
            ts=1000,
            message_type="text",
            text="hello",
            line_message_id=None,
        )

        ingestion.handle(conn, event)
        ingestion.handle(conn, event)

        count = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE line_message_id IS NULL"
        ).fetchone()[0]
        assert count == 2
