"""Integration test for the "room is left, then re-joined" scenario.

Per QA review (HIGH): `rooms.upsert_room` uses `ON CONFLICT DO NOTHING`, so
a JOIN event on a room that was previously LEFT (active=0) used to leave
`active` at 0 forever -- `list_active_room_ids()` would permanently exclude
a room the bot is actually back in. `ingestion.handle` now explicitly
reactivates the room on JOIN.
"""

import pytest

from app.db.engine import get_connection, init_schema
from app.models.domain import DomainEvent, DomainEventType
from app.repositories import rooms
from app.services import ingestion


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "test.db"
    connection = get_connection(str(db_path))
    init_schema(connection)
    yield connection
    connection.close()


class TestRoomRejoin:
    def test_join_then_leave_then_rejoin_ends_active(self, conn):
        ingestion.handle(
            conn, DomainEvent(type=DomainEventType.JOIN, room_id="G1", room_type="group", ts=1000)
        )
        ingestion.handle(conn, DomainEvent(type=DomainEventType.LEAVE, room_id="G1", ts=2000))
        ingestion.handle(
            conn, DomainEvent(type=DomainEventType.JOIN, room_id="G1", room_type="group", ts=3000)
        )

        room = rooms.get_room(conn, "G1")
        assert room["active"] == 1

        assert "G1" in rooms.list_active_room_ids(conn)

    def test_left_room_is_excluded_until_rejoined(self, conn):
        ingestion.handle(
            conn, DomainEvent(type=DomainEventType.JOIN, room_id="G1", room_type="group", ts=1000)
        )
        ingestion.handle(conn, DomainEvent(type=DomainEventType.LEAVE, room_id="G1", ts=2000))

        assert "G1" not in rooms.list_active_room_ids(conn)

        room = rooms.get_room(conn, "G1")
        assert room["active"] == 0
