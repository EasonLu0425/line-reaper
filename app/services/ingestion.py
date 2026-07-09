"""Ingestion service: persist incoming LINE events.

message -> upsert room + insert message
follow  -> no-op (see SECURITY note below)
join/leave -> update room.active

SECURITY: FOLLOW ("add as friend") must NEVER auto-register a
manager_profile. Adding the bot as a LINE friend is a public,
unauthenticated action any stranger can take with zero review -- if it
granted manager_profile status, any stranger could then DM the bot and
have app.services.query.is_manager_query treat them as a manager, letting
them read every room's open action items and summaries. Manager
registration instead requires proving knowledge of a shared secret over a
1:1 DM -- see app.services.query.is_manager_registration_attempt /
register_manager, invoked from app.api.webhook before the FOLLOW/MESSAGE
event ever reaches this module.
"""

from __future__ import annotations

import json
import logging
import sqlite3

from app.models.domain import DomainEvent, DomainEventType
from app.repositories import messages, rooms

logger = logging.getLogger(__name__)


def _resolve_room_id(event: DomainEvent) -> str | None:
    """Return the room key to persist a MESSAGE event under.

    Group/room chats already carry a `room_id` (LINE groupId/roomId).
    1:1 messages (source.type == "user", e.g. a manager DMing the bot)
    have no group/room id at all -- those are bucketed into a synthetic
    per-user room `user:{user_id}` so they still satisfy the `messages`
    table's NOT NULL room_id FK instead of crashing on insert.
    """
    if event.room_id:
        return event.room_id
    if event.user_id:
        return f"user:{event.user_id}"
    return None


def handle(conn: sqlite3.Connection, event: DomainEvent) -> None:
    if event.type == DomainEventType.MESSAGE:
        room_id = _resolve_room_id(event)
        if room_id is None:
            logger.warning(
                "Dropping message event with neither room_id nor user_id: ts=%s", event.ts
            )
            return

        room_type = event.room_type or ("user" if not event.room_id else "unknown")
        rooms.upsert_room(
            conn,
            room_id=room_id,
            name=None,
            room_type=room_type,
            added_at=event.ts,
        )
        messages.insert_message(
            conn,
            room_id=room_id,
            user_id=event.user_id,
            user_name=event.user_name,
            ts=event.ts,
            type_=event.message_type or "unknown",
            text=event.text,
            raw_json=json.dumps(event.raw),
            line_message_id=event.line_message_id,
        )
    elif event.type == DomainEventType.FOLLOW:
        # Intentionally NOT calling manager.upsert_manager_profile here --
        # see the module docstring's SECURITY note. FOLLOW alone must never
        # grant manager access.
        logger.info("New follow event from user_id=%s (not auto-registered)", event.user_id)
    elif event.type == DomainEventType.JOIN:
        rooms.upsert_room(
            conn,
            room_id=event.room_id,
            name=None,
            room_type=event.room_type or "unknown",
            added_at=event.ts,
        )
        # upsert_room only inserts-if-missing (ON CONFLICT DO NOTHING), so a
        # room that was previously left (active=0) and is now rejoined must
        # be explicitly reactivated here -- otherwise it stays excluded from
        # list_active_room_ids() forever even though the bot is back in it.
        rooms.set_active(conn, event.room_id, True)
    elif event.type == DomainEventType.LEAVE:
        rooms.set_active(conn, event.room_id, False)
    # UNFOLLOW / UNKNOWN: nothing to persist for now.
