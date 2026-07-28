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
