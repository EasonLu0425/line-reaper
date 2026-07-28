"""Message repository -- OpenSearch adapter.

Ports app.repositories.messages.find_unclassified / mark_classified onto
OpenSearch, now that message ingestion happens via an n8n workflow that
writes documents directly into OpenSearch instead of through this app's
SQLite insert path. Phase 1 only: read + mark-classified, mirroring the
SQLite repository's two functions.
"""

from __future__ import annotations

from typing import Optional

from app.opensearch.client import OpenSearchClient

# The read-alias spanning all per-quarter indices (see index template). Only
# ever used for reads -- see mark_classified below for why writes must not
# target it.
DEFAULT_INDEX = "line-reaper-messages"


def find_unclassified(
    client: OpenSearchClient,
    room_id: Optional[str] = None,
    index: str = DEFAULT_INDEX,
    size: int = 200,
) -> list[dict]:
    """Return docs not yet processed by an alerting-scan batch
    classification (`classified_at` absent), ordered by ts ascending
    (oldest first) -- the OpenSearch equivalent of
    app.repositories.messages.find_unclassified; see that docstring for
    why "not yet classified" beats a fixed time window.

    Each returned dict carries `_id` and `_index` from the search hit in
    addition to the document's own fields, since `mark_classified` needs
    both to issue a correctly targeted update (see its docstring).
    """
    must_not: list[dict] = [{"exists": {"field": "classified_at"}}]
    query: dict = {
        "query": {"bool": {"must_not": must_not}},
        "sort": [{"ts": "asc"}],
        "size": size,
    }
    if room_id is not None:
        query["query"]["bool"]["filter"] = [{"term": {"room_id": room_id}}]

    response = client.search(index, query)
    hits = response["hits"]["hits"]
    return [{**hit["_source"], "_id": hit["_id"], "_index": hit["_index"]} for hit in hits]


def find_by_room_in_window(
    client: OpenSearchClient,
    room_id: str,
    start: int,
    end: int,
    index: str = DEFAULT_INDEX,
    size: int = 1000,
) -> list[dict]:
    """Return `room_id`'s docs with `start <= ts <= end`, ordered by ts
    ascending -- the OpenSearch equivalent of
    app.repositories.messages.find_by_room_in_window, used by
    app.services.opensearch_summarizer.summarize_room.

    Each returned dict carries `_id`/`_index` alongside the document's own
    fields, matching the merge convention used by `find_unclassified` above
    (even though the summarizer itself only reads the source fields).
    """
    query: dict = {
        "query": {
            "bool": {
                "filter": [
                    {"term": {"room_id": room_id}},
                    {"range": {"ts": {"gte": start, "lte": end}}},
                ]
            }
        },
        "sort": [{"ts": "asc"}],
        "size": size,
    }

    response = client.search(index, query)
    hits = response["hits"]["hits"]
    return [{**hit["_source"], "_id": hit["_id"], "_index": hit["_index"]} for hit in hits]


def find_unextracted_files(
    client: OpenSearchClient,
    index: str = DEFAULT_INDEX,
    size: int = 200,
) -> list[dict]:
    """Return file-ish message docs (`message_type` in {file, image, video,
    audio}) not yet processed by app.services.document_extraction
    (`extracted_doc_type` absent), ordered by ts ascending (oldest first),
    same convention as `find_unclassified`.

    Each returned dict carries `_id`/`_index` from the search hit, needed by
    the write-back in app.services.document_extraction (see mark_classified's
    docstring above for why writes must target a doc's own `_index`, never
    the alias).
    """
    query: dict = {
        "query": {
            "bool": {
                "filter": [{"terms": {"message_type": ["file", "image", "video", "audio"]}}],
                "must_not": [{"exists": {"field": "extracted_doc_type"}}],
            }
        },
        "sort": [{"ts": "asc"}],
        "size": size,
    }

    response = client.search(index, query)
    hits = response["hits"]["hits"]
    return [{**hit["_source"], "_id": hit["_id"], "_index": hit["_index"]} for hit in hits]


def find_text_context(
    client: OpenSearchClient,
    room_id: str,
    around_ts: int,
    window_ms: int,
    index: str = DEFAULT_INDEX,
    size: int = 20,
) -> list[dict]:
    """Return `room_id`'s text messages (`message_type: "text"`) with
    `ts` within `[around_ts - window_ms, around_ts + window_ms]`, ordered by
    ts ascending -- used by app.services.document_extraction to gather
    nearby chat context for a file-ish message (e.g. "附上A公司的報價單" sent
    just before a file), since the file message itself is often
    uninformative on its own (e.g. `IMG_20260101.jpg`).
    """
    query: dict = {
        "query": {
            "bool": {
                "filter": [
                    {"term": {"room_id": room_id}},
                    {"term": {"message_type": "text"}},
                    {"range": {"ts": {"gte": around_ts - window_ms, "lte": around_ts + window_ms}}},
                ]
            }
        },
        "sort": [{"ts": "asc"}],
        "size": size,
    }

    response = client.search(index, query)
    hits = response["hits"]["hits"]
    return [{**hit["_source"], "_id": hit["_id"], "_index": hit["_index"]} for hit in hits]


def mark_classified(client: OpenSearchClient, docs: list[dict], classified_at: int) -> None:
    """Mark `docs` (as returned by `find_unclassified`) classified as of
    `classified_at` (epoch ms) so a later `find_unclassified` call no
    longer returns them. No-ops on an empty list.

    Each update targets `doc["_index"]` -- the concrete per-quarter index
    the doc actually lives in -- rather than the `line-reaper-messages`
    alias. `line-reaper-messages` spans multiple quarterly indices, and an
    update-by-id issued against an alias must resolve to exactly one
    concrete index; once a newer quarter's index joins the alias, an old
    doc's update can silently miss (or hit the wrong index) depending on
    write-index settings. Using the concrete `_index` captured at search
    time sidesteps that ambiguity entirely.
    """
    if not docs:
        return
    for doc in docs:
        client.update_doc(doc["_index"], doc["_id"], {"classified_at": classified_at})
