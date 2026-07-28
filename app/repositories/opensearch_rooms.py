"""Room repository -- OpenSearch adapter.

Ports app.repositories.rooms.list_active_room_ids onto OpenSearch. There is
no separate "rooms" table in OpenSearch (unlike the SQLite schema) -- "active
room" here means "has at least one message in the messages index",
optionally restricted to a recency window via `since_ms`, discovered via a
`terms` aggregation on `room_id` rather than a dedicated lookup table.
"""

from __future__ import annotations

from typing import Optional

from app.opensearch.client import OpenSearchClient

DEFAULT_INDEX = "line-reaper-messages"


def list_active_room_ids(
    client: OpenSearchClient,
    index: str = DEFAULT_INDEX,
    since_ms: Optional[int] = None,
    size: int = 1000,
) -> list[str]:
    """Return room_ids for all rooms with at least one message, optionally
    restricted to messages with `ts >= since_ms` -- used by the OpenSearch
    daily-summary job to discover which rooms to summarize when no explicit
    `--rooms` filter is given.

    `size` bounds the aggregation's own `size` (i.e. the max number of
    distinct room_ids returned), not the number of underlying documents
    scanned. When `since_ms` is omitted (None), the top-level `query` key is
    left out entirely rather than sent as `{"range": {"ts": {"gte": None}}}`
    -- OpenSearch would reject (or misinterpret) a literal `None` bound, so
    the recency filter is only included when a real value is given.
    """
    query: dict = {
        "size": 0,
        "aggs": {"active_rooms": {"terms": {"field": "room_id", "size": size}}},
    }
    if since_ms is not None:
        query["query"] = {"range": {"ts": {"gte": since_ms}}}

    response = client.search(index, query)
    buckets = response["aggregations"]["active_rooms"]["buckets"]
    return [bucket["key"] for bucket in buckets]


def get_room_name(client: OpenSearchClient, room_id: str, index: str = DEFAULT_INDEX) -> str:
    """Return `room_id`'s display name, or `""` if unknown.

    There is no separate "rooms" table to look this up in -- every message
    doc already carries the `room_name` its own n8n ingestion resolved at
    write time (see the `取得群組摘要` step in the ingestion workflow), so
    this just finds the most recent message with a non-empty `room_name`
    for that room instead. Returns `""` (not None) when no message in
    `room_id` has ever had a non-empty `room_name` -- e.g. a 1:1 DM's
    synthetic room, or a LINE "room" (multi-person chat, not "group"),
    which has no name concept on LINE's platform at all regardless of n8n.
    """
    query = {
        "size": 1,
        "sort": [{"ts": "desc"}],
        "query": {
            "bool": {
                "filter": [
                    {"term": {"room_id": room_id}},
                    {"exists": {"field": "room_name"}},
                ],
                "must_not": [{"term": {"room_name": ""}}],
            }
        },
    }
    response = client.search(index, query)
    hits = response["hits"]["hits"]
    if not hits:
        return ""
    return hits[0]["_source"].get("room_name") or ""
