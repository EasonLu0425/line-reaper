"""Manager identity discovery for the OpenSearch alerting path.

The old webhook-based manager-registration flow
(`app.services.query.is_manager_registration_attempt` /
`register_manager`, wired through `/webhook`) can no longer fire once LINE's
webhook is pointed at the external n8n ingestion workflow instead of this
app -- `/webhook` never receives traffic anymore. Rather than add a
dedicated OpenSearch index just to persist one value (a manager's LINE
user_id), this module re-derives it from OpenSearch instead: a 1:1 DM whose
exact text matches `Settings.manager_registration_secret` is still sitting
in OpenSearch (n8n writes every message, including 1:1 DMs), so a read-only
query finds it.

The first time discovery succeeds, the found id is cached in a small local
JSON state file (`DEFAULT_STATE_PATH`, gitignored, separate from `.env` --
this is program-discovered runtime state, not user-authored config, so it
deliberately does not live in `.env`/`jobs.configure`'s territory) so every
subsequent run reads the cache instead of re-querying. `Settings.
manager_line_user_id`, when set, is a manual override that still takes
priority over the cache. Deleting the state file forces re-discovery on the
next run.
"""

from __future__ import annotations

import hmac
import json
import logging
from pathlib import Path
from typing import Optional

from app.config import Settings
from app.opensearch.client import OpenSearchClient

logger = logging.getLogger(__name__)

DEFAULT_INDEX = "line-reaper-messages"
DEFAULT_STATE_PATH = Path(".line_reaper_state.json")


def find_registered_manager_user_id(
    client: OpenSearchClient, secret: str, index: str = DEFAULT_INDEX, size: int = 200
) -> Optional[str]:
    """Find the `user_id` of the 1:1 DM sender whose message text exactly
    matches `secret`.

    Fails closed: an empty/falsy `secret` returns `None` immediately with no
    query issued at all -- mirroring
    `app.services.query.is_manager_registration_attempt`'s security default
    that registration is disabled until an operator explicitly sets a
    secret (FOLLOW is a public, unauthenticated action; it must never by
    itself grant manager access).

    The OpenSearch query only narrows the candidate set (1:1 DM text
    messages, most recent first, capped at `size`) -- it is deliberately
    NOT used to perform the actual security-critical comparison, since
    analyzed full-text `match` queries could false-positive/negative on a
    secret containing punctuation or whitespace. The real check is a
    constant-time `hmac.compare_digest` in Python against each candidate's
    raw `text`, exactly mirroring the old webhook code's comparison.
    """
    if not secret:
        return None

    query: dict = {
        "query": {
            "bool": {
                "filter": [
                    {"term": {"source_type": "user"}},
                    {"term": {"message_type": "text"}},
                ]
            }
        },
        "sort": [{"ts": "desc"}],
        "size": size,
    }

    response = client.search(index, query)
    hits = response["hits"]["hits"]

    secret_bytes = secret.encode("utf-8")
    for hit in hits:
        text = hit["_source"].get("text")
        if text is None:
            continue
        if hmac.compare_digest(text.encode("utf-8"), secret_bytes):
            return hit["_source"].get("user_id")

    return None


def _read_cached_manager_user_id(state_path: Path) -> Optional[str]:
    """Best-effort read: a missing file, unreadable file, or malformed JSON
    is treated as a cache miss (return None), never raised -- a corrupt
    cache must fall back to re-discovery, not crash the scan job.
    """
    if not state_path.exists():
        return None
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("Failed to read manager-id cache at %s; will re-discover", state_path)
        return None
    user_id = data.get("manager_user_id")
    return user_id if isinstance(user_id, str) and user_id else None


def _write_cached_manager_user_id(state_path: Path, user_id: str) -> None:
    """Best-effort write: a failure here (e.g. read-only filesystem) is
    logged, not raised -- discovery already succeeded and the caller still
    has a valid `user_id` to use for this run; failing to cache it just
    means the next run re-discovers instead of crashing this one.
    """
    try:
        state_path.write_text(json.dumps({"manager_user_id": user_id}), encoding="utf-8")
    except OSError:
        logger.warning("Failed to write manager-id cache at %s", state_path)


def resolve_manager_user_id(
    client: OpenSearchClient, settings: Settings, state_path: Path = DEFAULT_STATE_PATH
) -> Optional[str]:
    """Resolve the manager's LINE user_id, in priority order:

    1. `settings.manager_line_user_id`, if set (manual override, no query,
       no cache read at all).
    2. The local JSON state cache at `state_path`, if a previous run already
       discovered and cached it.
    3. A live OpenSearch lookup via `find_registered_manager_user_id`
       against `settings.manager_registration_secret` -- on success, the
       result is cached to `state_path` before returning, so the next call
       hits step 2 instead of repeating the query.
    """
    if settings.manager_line_user_id:
        return settings.manager_line_user_id

    cached = _read_cached_manager_user_id(state_path)
    if cached:
        return cached

    found = find_registered_manager_user_id(client, settings.manager_registration_secret)
    if found:
        _write_cached_manager_user_id(state_path, found)
    return found
