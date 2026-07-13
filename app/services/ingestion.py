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

from app.line.client import LineClient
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


def _fetch_group_name(room_id: str | None, channel_access_token: str) -> str | None:
    """Best-effort group display name lookup via LINE's getGroupSummary API.

    Called once on JOIN so pushed alerts can show a human-readable room name
    (see app.services.notifier.format_action_item_message) instead of the
    raw groupId. Returns None -- leaving the room keyed only by its groupId,
    the pre-existing behavior -- if no token is configured or the API call
    fails for any reason (e.g. bot not fully joined yet, plan restrictions).
    Must never raise: a failure here must not abort JOIN handling.
    """
    if not channel_access_token or not room_id:
        return None
    try:
        summary = LineClient(channel_access_token).get_group_summary(room_id)
        return summary.get("group_name")
    except Exception:
        logger.warning("Failed to fetch group summary for room_id=%s", room_id, exc_info=True)
        return None


def handle(conn: sqlite3.Connection, event: DomainEvent, channel_access_token: str = "") -> None:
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
        room_name = _fetch_group_name(event.room_id, channel_access_token)
        rooms.upsert_room(
            conn,
            room_id=event.room_id,
            name=room_name,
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
