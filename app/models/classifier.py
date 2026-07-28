"""Pydantic schema for the LLM classifier's validated output.

Split out of the former `app.models.domain` module (which held the
now-deleted LINE-webhook DomainEvent/DomainEventType/ActionItemStatus
models) so `app.services.classifier` -- and the OpenSearch-based alerting
pipeline that depends on it -- keeps a real, concrete type to validate
against without pulling in the legacy SQLite/webhook domain models.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class ClassifierResult(BaseModel):
    """Validated output schema for the LLM classifier."""

    is_action_item: bool
    description: Optional[str] = None
    confidence: float = Field(ge=0.0, le=1.0)
