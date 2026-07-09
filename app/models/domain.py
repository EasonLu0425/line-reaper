"""Pydantic domain models shared across services, repositories and API layers.

These are plain data schemas (no business logic), so they are implemented for
real rather than stubbed out -- tests need concrete types to construct
fixtures against.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class DomainEventType(str, Enum):
    MESSAGE = "message"
    FOLLOW = "follow"
    UNFOLLOW = "unfollow"
    JOIN = "join"
    LEAVE = "leave"
    UNKNOWN = "unknown"


class DomainEvent(BaseModel):
    """Normalized representation of a single LINE webhook event."""

    type: DomainEventType
    room_id: Optional[str] = None
    room_type: Optional[str] = None
    user_id: Optional[str] = None
    user_name: Optional[str] = None
    ts: int
    message_type: Optional[str] = None
    text: Optional[str] = None
    reply_token: Optional[str] = None
    line_message_id: Optional[str] = None
    raw: dict[str, Any] = Field(default_factory=dict)


class ActionItemStatus(str, Enum):
    OPEN = "open"
    NOTIFIED = "notified"
    RESOLVED = "resolved"


class ClassifierResult(BaseModel):
    """Validated output schema for the LLM classifier."""

    is_action_item: bool
    description: Optional[str] = None
    confidence: float = Field(ge=0.0, le=1.0)
