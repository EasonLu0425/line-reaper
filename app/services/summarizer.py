"""Summarizer service: build a period summary for a room via the classifier LLM."""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from app.repositories import messages, summaries


def summarize_room(
    conn: sqlite3.Connection,
    room_id: str,
    start: int,
    end: int,
    classifier: Any,
    persist: bool = True,
) -> str:
    """Summarize `room_id`'s messages in [start, end] and return the text.

    `classifier` is a plain `Callable[[str], str]` (the same "prompt in,
    text out" shape as the `llm_call` injected into
    `app.services.classifier.Classifier`) -- summaries are free-form text,
    not schema-validated, so the heavier `Classifier` wrapper is not used
    here.

    `persist`: when False (used by --dry-run previews), the summary is
    computed and returned but never written to the `summaries` table --
    this lets a dry run read real messages for an accurate preview
    without polluting production data with placeholder/preview rows.
    """
    room_messages = messages.find_by_room_in_window(conn, room_id, start, end)

    if not room_messages:
        summary_text = "此區間內無訊息。"
    else:
        prompt = _build_prompt(room_id, room_messages)
        response = classifier(prompt)
        summary_text = response if isinstance(response, str) else str(response)

    if persist:
        summaries.create_summary(
            conn,
            room_id=room_id,
            period_start=start,
            period_end=end,
            summary_text=summary_text,
            generated_at=int(time.time() * 1000),
        )

    return summary_text


def _build_prompt(room_id: str, room_messages: list[Any]) -> str:
    lines = "\n".join(
        f"[{row['user_name'] or row['user_id'] or 'unknown'}] {row['text'] or ''}"
        for row in room_messages
    )
    return (
        f"Summarize the following chat conversation from room {room_id} in "
        "concise bullet points highlighting key topics and decisions. "
        "Respond in Traditional Chinese (繁體中文), not Simplified Chinese.\n\n" + lines
    )
