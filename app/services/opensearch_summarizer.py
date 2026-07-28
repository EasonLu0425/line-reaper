"""Summarizer service -- OpenSearch adapter.

Mirrors app.services.summarizer.summarize_room exactly, swapping the SQLite
`messages`/`summaries` repositories for their OpenSearch counterparts.
`_build_prompt`'s dict-style field access works unchanged on the OpenSearch
message dicts (see app.repositories.opensearch_messages.find_by_room_in_window),
so its logic is copied verbatim from the SQLite version.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from app.opensearch.client import OpenSearchClient
from app.repositories import opensearch_messages, opensearch_summaries


def summarize_room(
    client: OpenSearchClient,
    room_id: str,
    start: int,
    end: int,
    classifier: Callable[[str], str],
    persist: bool = True,
    room_name: str = "",
) -> str:
    """Summarize `room_id`'s messages in [start, end] and return the text.

    `classifier` is a plain `Callable[[str], str]` (the same "prompt in,
    text out" shape as the `llm_call` injected into
    `app.services.classifier.Classifier`) -- summaries are free-form text,
    not schema-validated, so the heavier `Classifier` wrapper is not used
    here.

    `persist`: when False (used by --dry-run previews), the summary is
    computed and returned but never written to `line-reaper-summaries` --
    this lets a dry run read real messages for an accurate preview without
    polluting production data with placeholder/preview docs.
    """
    room_messages = opensearch_messages.find_by_room_in_window(client, room_id, start, end)

    if not room_messages:
        summary_text = "此區間內無訊息。"
    else:
        prompt = _build_prompt(room_id, room_messages)
        response = classifier(prompt)
        summary_text = response if isinstance(response, str) else str(response)

    if persist:
        opensearch_summaries.create_summary(
            client,
            room_id=room_id,
            period_start=start,
            period_end=end,
            summary_text=summary_text,
            generated_at=int(time.time() * 1000),
            room_name=room_name,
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
