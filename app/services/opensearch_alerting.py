"""Alerting service -- OpenSearch adapter.

Ports app.services.alerting.scan_and_alert onto OpenSearch, now that message
ingestion happens via an n8n workflow that writes documents directly into
OpenSearch instead of through this app's SQLite insert path (see
app.repositories.opensearch_messages). Mirrors that module's batch-LLM-
classification structure and docstring style, adapted to OpenSearch dicts
(each carrying `_id`/`_index`, see opensearch_messages.find_unclassified)
instead of sqlite3.Row, and with the old two-state
"classified vs action-item-pending-notification" design (an `action_items`
SQLite table) collapsed into OpenSearch's single `classified_at` field: a
message stays unclassified until it is either judged not an action item, or
successfully pushed as one. A push failure therefore causes that message's
classification to be retried next run alongside the push -- a deliberate
simplification, acceptable since `ANALYSIS_MODE=claude_cli` costs no
metered tokens for this bot's operator.

`BatchClassifier.classify_batch` (app.services.classifier, unmodified) is
hardcoded to int message ids. LINE's `line_message_id` is always a numeric
string (LINE's own id format), so `int(line_message_id)` safely bridges
OpenSearch's string doc ids into that int-keyed contract.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from app.repositories import opensearch_messages
from app.services.notifier import chunk_action_items_for_push

logger = logging.getLogger(__name__)

DEFAULT_MAX_MESSAGES_PER_ROOM_PER_SCAN = 200
# Global cap across *all* rooms combined in one scan (unlike the old SQLite
# version's per-room-only cap) -- opensearch_messages.find_unclassified has
# no per-room pagination, so there is no way to fetch "up to N per room"
# directly from OpenSearch; fetching a flat batch and grouping client-side
# is the only option. This is a known, deliberate simplification
# appropriate for this bot's personal/low-room-count scale: since
# find_unclassified sorts by ts ascending (oldest first) with a single
# global size cap, if total unclassified volume across all rooms exceeds
# `fetch_size`, only the globally-oldest messages are fetched -- and if
# those all happen to belong to one unusually busy room, other rooms can be
# starved out of a scan entirely until the busy room's backlog drains. A
# deployment monitoring many high-volume rooms simultaneously would need a
# smarter (per-room-paginated) fetch strategy; this is not implemented here.
DEFAULT_FETCH_SIZE = 3000


def scan_and_alert(
    client: Any,
    classifier: Any,
    notifier: Any,
    dry_run: bool = False,
    max_messages_per_room: int = DEFAULT_MAX_MESSAGES_PER_ROOM_PER_SCAN,
    manager_role: str = "",
    fetch_size: int = DEFAULT_FETCH_SIZE,
    analysis_mode: str = "llm",
) -> list[str]:
    """Group every not-yet-classified OpenSearch message doc
    (`classified_at` absent, see
    `app.repositories.opensearch_messages.find_unclassified`) by room, and
    for each room with at least one such message call
    `classifier.classify_batch` once to judge every message in that room's
    batch (see `app.services.classifier.BatchClassifier`), pushing every
    positive result across every room in as few batched
    `notifier.notify_batch` calls as fit within LINE's message size limit
    (see `app.services.notifier.chunk_action_items_for_push`) instead of
    one push per action item.

    See `DEFAULT_FETCH_SIZE` above for the important caveat that `fetch_size`
    is a *global* cap across all rooms combined, not per-room.

    A message is left unclassified (`classified_at` still null) until it is
    either judged not an action item, or successfully pushed as one -- see
    module docstring for why a failed push retries classification too on
    the next scan, rather than tracking pending-but-unpushed items in a
    separate persistent state.

    `dry_run`: read-only preview. No `mark_classified` call happens and
    `notifier.notify_batch` is never invoked; message ids with a positive
    classification are still returned as a preview of what would be pushed.

    `analysis_mode`: `"llm"` (default) builds a self-contained prompt with
    the judgment instructions embedded inline as Python string literals
    (see `_build_batch_prompt`). `"claude_cli"` instead builds a prompt by
    reading `.claude/skills/create-action-items/SKILL.md`'s judgment
    criteria and embedding that text directly (see
    `_build_claude_cli_invocation` / `_load_skill_criteria`) -- both modes
    end up sending a single self-contained text-in/text-out request either
    way (deliberately NOT a live `/create-action-items` slash-command
    invocation -- see `_build_claude_cli_invocation`'s docstring for why),
    just with the wording for the claude_cli case sourced from one shared
    file instead of duplicated per call.
    """
    unclassified = [
        msg for msg in opensearch_messages.find_unclassified(client, size=fetch_size) if msg.get("text")
    ]

    msgs_by_room: dict[str, list[dict]] = {}
    for msg in unclassified:
        room_msgs = msgs_by_room.setdefault(msg["room_id"], [])
        if len(room_msgs) < max_messages_per_room:
            room_msgs.append(msg)

    to_mark_done: list[dict] = []
    pending_action_items: list[dict] = []

    build_prompt = (
        _build_claude_cli_invocation if analysis_mode == "claude_cli" else _build_batch_prompt
    )

    for room_id, room_msgs in msgs_by_room.items():
        by_int_id = {int(msg["line_message_id"]): msg for msg in room_msgs}
        try:
            results = classifier.classify_batch(
                build_prompt(by_int_id, manager_role), expected_message_ids=set(by_int_id.keys())
            )
        except Exception:
            # A malformed/unparseable batch response must not abort the
            # whole scan -- log and skip this room; its messages stay
            # unclassified and will be retried on the next scan.
            logger.exception(
                "Failed to batch-classify room_id=%s (%d message(s)); skipping this room this scan",
                room_id,
                len(room_msgs),
            )
            continue

        for int_id, msg in by_int_id.items():
            result = results.get(int_id)
            if result is None or not result.is_action_item:
                to_mark_done.append(msg)
                continue
            pending_action_items.append({**msg, "description": result.description or msg.get("text")})

    if not dry_run and to_mark_done:
        opensearch_messages.mark_classified(client, to_mark_done, int(time.time() * 1000))

    if dry_run:
        # Preview only: report the would-be-pushed message ids, but never
        # persist (mark_classified) or push.
        return [msg["line_message_id"] for msg in pending_action_items]

    result_ids: list[str] = []
    for chunk in chunk_action_items_for_push(pending_action_items):
        try:
            notifier.notify_batch(chunk)
        except Exception:
            # The push failed -- leave this chunk's messages unclassified so
            # the next scan retries both classification and push together
            # (see module docstring for why this collapsed retry is an
            # acceptable simplification here). Other chunks are unaffected.
            logger.exception(
                "Failed to push batched notification for line_message_ids=%s; "
                "leaving classified_at unset for retry",
                [msg["line_message_id"] for msg in chunk],
            )
            continue

        opensearch_messages.mark_classified(client, chunk, int(time.time() * 1000))
        result_ids.extend(msg["line_message_id"] for msg in chunk)

    return result_ids


def _build_batch_prompt(by_int_id: dict[int, dict], manager_role: str = "") -> str:
    """Build the batch-classification prompt for one room's worth of
    messages, each tagged with its int-cast `line_message_id` (see module
    docstring for why `int(line_message_id)` is safe).

    Adapted from `app.services.alerting._build_batch_prompt` (not imported
    -- that one is typed against `sqlite3.Row`); wording/manager_role
    conditional logic is copied verbatim from there. See that function's
    docstring for why `manager_role` (from `app.config.Settings.manager_role`)
    is injected instead of a fixed IT-flavored example.
    """
    lines = "\n".join(f"[message_id={int_id}] {msg['text']}" for int_id, msg in by_int_id.items())
    if manager_role:
        judge_instruction = (
            f'The manager reading the results has this role: "{manager_role}". '
            "Judge each message by whether someone in that role would need "
            "to personally follow up on it -- what counts as follow-up-"
            "worthy varies by role (e.g. a system outage matters to an IT "
            "manager, a customer threatening to cancel matters to a sales "
            "manager, a safety incident matters to an operations manager); "
            "judge from that specific role's perspective, not a generic "
            "notion of 'urgent'."
        )
    else:
        judge_instruction = (
            "Determine whether each message represents an action item a "
            "manager needs to personally follow up on (e.g. an unresolved "
            "problem, a customer or process issue, an explicit request for "
            "the manager's attention)."
        )
    return (
        "Below are recent chat messages from a company group chat, each "
        "prefixed with its message_id. " + judge_instruction + " Not "
        "routine chit-chat or small talk. Respond with a JSON array only, "
        "exactly one object per input message_id (do not omit or invent "
        'ids), in this exact shape: [{"message_id": int, "is_action_item": '
        'bool, "description": str|null, "confidence": float}]. If '
        "is_action_item is true, write description in Traditional Chinese "
        "(繁體中文), not "
        "Simplified Chinese, matching the language of the original "
        "message.\n\n" + lines
    )


CREATE_ACTION_ITEMS_SKILL_PATH = (
    Path(__file__).resolve().parents[2] / ".claude" / "skills" / "create-action-items" / "SKILL.md"
)


def _load_skill_criteria(skill_path: Path = CREATE_ACTION_ITEMS_SKILL_PATH) -> str:
    """Read `.claude/skills/create-action-items/SKILL.md` and strip its YAML
    frontmatter, returning just the markdown instructions body.

    Read fresh on every call rather than cached -- this file is tiny, and a
    long-running process would otherwise never pick up an edited skill file
    without a restart. Not a concern at this bot's scale (a handful of
    calls per scheduled scan, not a hot path).
    """
    text = skill_path.read_text(encoding="utf-8")
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + len("\n---") :]
    return text.strip()


def _build_claude_cli_invocation(by_int_id: dict[int, dict], manager_role: str = "") -> str:
    """Build a fully self-contained prompt for the local `claude` CLI by
    embedding `.claude/skills/create-action-items/SKILL.md`'s judgment
    criteria directly, followed by this call's actual data.

    Deliberately NOT a runtime `/create-action-items <data>` slash-command
    invocation: that would require the headless `claude -p` process to
    resolve/read the skill itself mid-call, which risks a tool-permission
    prompt with no TTY to answer it -- exactly the kind of thing that would
    silently hang a cron job until `app.services.claude_cli`'s subprocess
    timeout kills it. Reading the skill file's content into the prompt
    ourselves keeps the actual `claude -p` call a single self-contained
    text-in/text-out request (same shape as `_build_batch_prompt`, and
    already proven safe for unattended execution), while still keeping the
    judgment wording sourced from one shared file instead of duplicated
    between this module and `_build_batch_prompt`.
    """
    payload = {
        "manager_role": manager_role,
        "messages": [{"message_id": int_id, "text": msg["text"]} for int_id, msg in by_int_id.items()],
    }
    return _load_skill_criteria() + "\n\n## Input\n\n" + json.dumps(payload, ensure_ascii=False)
