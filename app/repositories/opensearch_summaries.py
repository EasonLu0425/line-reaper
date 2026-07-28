"""Summary repository -- OpenSearch adapter.

Ports app.repositories.summaries.create_summary onto OpenSearch, writing
into the `line-reaper-summaries` alias (backed by quarterly indices, same
pattern as `line-reaper-messages`).
"""

from __future__ import annotations

from app.opensearch.client import OpenSearchClient

DEFAULT_INDEX = "line-reaper-summaries"


def create_summary(
    client: OpenSearchClient,
    room_id: str,
    period_start: int,
    period_end: int,
    summary_text: str,
    generated_at: int,
    room_name: str = "",
    index: str = DEFAULT_INDEX,
) -> None:
    """Write a daily-summary doc, keyed by `f"{room_id}:{period_start}:{period_end}"`
    so a rerun for the same room/period idempotently overwrites the same
    doc via `OpenSearchClient.index_doc` rather than creating a duplicate.
    """
    doc_id = f"{room_id}:{period_start}:{period_end}"
    body = {
        "room_id": room_id,
        "room_name": room_name,
        "period_start": period_start,
        "period_end": period_end,
        "summary_text": summary_text,
        "generated_at": generated_at,
    }
    client.index_doc(index, doc_id, body)
