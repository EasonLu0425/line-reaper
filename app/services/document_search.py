"""Search-and-correlate: find files near a keyword mention in the same room.

Real-world need this serves: someone mentions a document (e.g. "報價單") in a
text message, and the actual file was sent as a separate LINE message
(attachment) in the same room, usually close in time to the mention. This
module bridges "a message mentioning X" to "the actual file(s) near that
mention" via two OpenSearch queries -- no LLM/entity-extraction involved
here, that's a later increment.

Follows the same call/return conventions established in
app.repositories.opensearch_messages: `client.search(index, query)` returns
the parsed response body, and hits are re-shaped into `{**hit["_source"],
"_id": hit["_id"]}` dicts for callers.
"""

from __future__ import annotations

from typing import Any

from app.opensearch.client import OpenSearchClient

# The read-alias spanning all per-quarter indices (see index template) --
# same default as app.repositories.opensearch_messages.
DEFAULT_INDEX = "line-reaper-messages"

# message_type values that represent an attachment rather than plain text.
FILE_MESSAGE_TYPES = ["file", "image", "video", "audio"]


def find_files_near_mention(
    client: OpenSearchClient,
    keyword: str,
    room_id: str | None = None,
    window_ms: int = 24 * 60 * 60 * 1000,
    max_mentions: int = 20,
    max_files_per_mention: int = 10,
    index: str = DEFAULT_INDEX,
) -> list[dict[str, Any]]:
    """Find file-ish messages sent near text messages mentioning `keyword`.

    Two-step search:
    1. Find text messages (`message_type: "text"`) matching `keyword`,
       optionally filtered to `room_id`, most recent first, capped to
       `max_mentions`.
    2. For each such "mention", find file-ish messages
       (`message_type` in {file, image, video, audio}) in the *mention's
       own* room (not the caller-supplied `room_id` filter, since omitting
       `room_id` lets mentions span rooms) within `[ts - window_ms, ts +
       window_ms]`, capped to `max_files_per_mention`.

    Returns one entry per mention -- including mentions with zero nearby
    files (`"candidate_files": []`) -- since "no file found near this
    mention" is meaningfully different from "no message mentioned it at
    all" and callers need to be able to tell the two apart.

    Raises `ValueError` on an empty/falsy `keyword`: an empty `match` query
    behaves unpredictably across OpenSearch versions, so this is guarded at
    the boundary rather than silently sent through.
    """
    if not keyword:
        raise ValueError("keyword must not be empty")

    mention_query = _build_mention_query(keyword, room_id, max_mentions)
    mention_response = client.search(index, mention_query)
    mention_hits = mention_response["hits"]["hits"]

    results: list[dict[str, Any]] = []
    for hit in mention_hits:
        mention = {**hit["_source"], "_id": hit["_id"]}
        file_query = _build_file_query(
            mention["room_id"], mention["ts"], window_ms, max_files_per_mention
        )
        file_response = client.search(index, file_query)
        file_hits = file_response["hits"]["hits"]
        candidate_files = [{**fh["_source"], "_id": fh["_id"]} for fh in file_hits]
        results.append({"mention": mention, "candidate_files": candidate_files})

    return results


def _build_mention_query(keyword: str, room_id: str | None, size: int) -> dict[str, Any]:
    filter_clauses: list[dict[str, Any]] = [{"term": {"message_type": "text"}}]
    if room_id is not None:
        filter_clauses.append({"term": {"room_id": room_id}})

    return {
        "query": {
            "bool": {
                "must": [{"match": {"text": keyword}}],
                "filter": filter_clauses,
            }
        },
        "sort": [{"ts": "desc"}],
        "size": size,
    }


def _build_file_query(
    room_id: str, mention_ts: int, window_ms: int, size: int
) -> dict[str, Any]:
    return {
        "query": {
            "bool": {
                "filter": [
                    {"term": {"room_id": room_id}},
                    {"terms": {"message_type": FILE_MESSAGE_TYPES}},
                    {
                        "range": {
                            "ts": {
                                "gte": mention_ts - window_ms,
                                "lte": mention_ts + window_ms,
                            }
                        }
                    },
                ]
            }
        },
        "sort": [{"ts": "asc"}],
        "size": size,
    }
