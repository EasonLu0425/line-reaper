"""Parse raw LINE webhook payloads into normalized DomainEvent objects.

Unknown event types must NOT raise -- they are mapped to
DomainEventType.UNKNOWN with the original event dict preserved in `raw`.
"""

from __future__ import annotations

from typing import Any

from app.models.domain import DomainEvent, DomainEventType

_KNOWN_TYPES = {
    "message": DomainEventType.MESSAGE,
    "follow": DomainEventType.FOLLOW,
    "unfollow": DomainEventType.UNFOLLOW,
    "join": DomainEventType.JOIN,
    "leave": DomainEventType.LEAVE,
}


def _parse_single(raw_event: dict[str, Any]) -> DomainEvent:
    event_type = _KNOWN_TYPES.get(raw_event.get("type", ""), DomainEventType.UNKNOWN)
    source = raw_event.get("source") or {}

    message = raw_event.get("message") or {}

    return DomainEvent(
        type=event_type,
        room_id=source.get("groupId") or source.get("roomId"),
        room_type=source.get("type"),
        user_id=source.get("userId"),
        ts=raw_event.get("timestamp", 0),
        message_type=message.get("type"),
        text=message.get("text"),
        reply_token=raw_event.get("replyToken"),
        line_message_id=message.get("id"),
        raw=raw_event,
    )


def parse(payload: dict[str, Any]) -> list[DomainEvent]:
    """Parse a LINE webhook payload (dict with an `events` list).

    Unknown event types must NOT raise -- they are mapped to
    DomainEventType.UNKNOWN with the original event dict preserved in `raw`.
    """
    return [_parse_single(raw_event) for raw_event in payload.get("events", [])]
