"""Unit tests for app.services.ingestion.handle (RED phase -- expected to FAIL)."""

from unittest.mock import MagicMock, patch

from app.models.domain import DomainEvent, DomainEventType
from app.services import ingestion


class TestIngestionHandle:
    def test_message_event_upserts_room_and_inserts_message(self):
        conn = MagicMock()
        event = DomainEvent(
            type=DomainEventType.MESSAGE,
            room_id="G1",
            room_type="group",
            user_id="U1",
            user_name="Alice",
            ts=1000,
            message_type="text",
            text="hi",
        )

        with patch("app.repositories.rooms.upsert_room") as mock_upsert_room, patch(
            "app.repositories.messages.insert_message"
        ) as mock_insert_message:
            ingestion.handle(conn, event)

            mock_upsert_room.assert_called_once()
            mock_insert_message.assert_called_once()

    def test_second_message_in_same_room_does_not_create_duplicate_room(self):
        conn = MagicMock()
        event1 = DomainEvent(
            type=DomainEventType.MESSAGE, room_id="G1", room_type="group",
            user_id="U1", user_name="Alice", ts=1000, message_type="text", text="hi",
        )
        event2 = DomainEvent(
            type=DomainEventType.MESSAGE, room_id="G1", room_type="group",
            user_id="U1", user_name="Alice", ts=2000, message_type="text", text="second",
        )

        with patch("app.repositories.rooms.upsert_room") as mock_upsert_room, patch(
            "app.repositories.messages.insert_message"
        ):
            ingestion.handle(conn, event1)
            ingestion.handle(conn, event2)

            # upsert_room is idempotent by design (INSERT OR IGNORE semantics),
            # so it is safe -- and expected -- to be called on every message,
            # while the underlying `rooms` table never gains a duplicate row.
            assert mock_upsert_room.call_count == 2

    def test_follow_event_does_not_write_manager_profile(self):
        # SECURITY regression test: FOLLOW ("add as friend") is a public,
        # unauthenticated action any stranger can take, so it must NEVER
        # auto-register a manager_profile (previously it did -- see the
        # SECURITY note in app.services.ingestion's module docstring).
        # Manager registration now requires a shared-secret DM, handled by
        # app.services.query.is_manager_registration_attempt /
        # register_manager before an event ever reaches ingestion.handle.
        conn = MagicMock()
        event = DomainEvent(type=DomainEventType.FOLLOW, user_id="U999", ts=1000)

        with patch("app.repositories.manager.upsert_manager_profile") as mock_upsert:
            ingestion.handle(conn, event)

            assert mock_upsert.call_count == 0

    def test_leave_event_sets_room_inactive(self):
        conn = MagicMock()
        event = DomainEvent(type=DomainEventType.LEAVE, room_id="G777", ts=1000)

        with patch("app.repositories.rooms.set_active") as mock_set_active:
            ingestion.handle(conn, event)

            mock_set_active.assert_called_once_with(conn, "G777", False)
