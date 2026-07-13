"""Alerting service: batch LLM classification + action_items state machine.

Previously used a keyword-based prescreen (question marks / @mentions /
urgent keywords) to decide which messages were even worth an LLM call. That
was dropped: any message not matching the keyword list was silently never
classified at all, no matter how urgent, and real messages (e.g. "倉儲系統的
出貨單好像怪怪的，列印出來品項數量都是0" -- no question mark, no @mention, no
exact "急件" match) fell through invisibly. Every message in the scan window
is now classified via `app.services.classifier.BatchClassifier`, one LLM
call per room per scan (not per message), so cost stays bounded by active
room count rather than message volume while fixing the recall gap.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from typing import Any

from app.repositories import action_items, messages

logger = logging.getLogger(__name__)


def _notify_and_transition(conn: sqlite3.Connection, action_item_id: int, notifier: Any) -> bool:
    """Push the notification *before* committing the "notified" transition.

    If `notifier.notify` raises (network timeout, invalid token, rate
    limit, ...), the action item is left in "open" status rather than
    being marked "notified" without an actual successful push -- so a
    later `scan_and_alert` run (via the "open" retry pass below) will
    pick it back up and try again, instead of the item being silently
    lost forever.
    """
    try:
        item = action_items.get(conn, action_item_id)
        if item is None:
            return False
        notifier.notify(item)
    except Exception:
        logger.exception(
            "Failed to push notification for action_item_id=%s; leaving status=open for retry",
            action_item_id,
        )
        return False

    try:
        return action_items.transition(conn, action_item_id, from_status="open", to_status="notified")
    except Exception:
        # The push already succeeded at this point; a persistence hiccup
        # recording the transition must not crash the whole scan.
        logger.exception(
            "Push succeeded but failed to transition action_item_id=%s to notified",
            action_item_id,
        )
        return False


DEFAULT_MAX_MESSAGES_PER_ROOM_PER_SCAN = 200


def scan_and_alert(
    conn: sqlite3.Connection,
    classifier: Any,
    notifier: Any,
    dry_run: bool = False,
    max_messages_per_room: int = DEFAULT_MAX_MESSAGES_PER_ROOM_PER_SCAN,
    manager_role: str = "",
) -> list[int]:
    """Group every not-yet-classified message (`messages.classified_at IS
    NULL`, see `app.repositories.messages.find_unclassified`) by room, and
    for each room with at least one such message call
    `classifier.classify_batch` once (see
    `app.services.classifier.BatchClassifier`) to judge every message in
    that room's batch, then advance the action_items state machine +
    `notifier` for each positive result.

    Reads by "not yet classified" rather than a fixed recent time window --
    a window has to be tuned to exactly match the cron interval (too wide
    re-classifies the same messages repeatedly; too narrow silently skips
    messages if a scan runs late), while "not yet classified" is correct
    regardless of timing. Each room's batch is capped to the oldest
    `max_messages_per_room` unclassified messages per scan, so a long
    backlog (e.g. after an extended outage) drains gradually across
    multiple scans instead of flooding a single LLM call.

    Also retries any pre-existing "open" action items first (created on a
    previous run whose LINE push failed), so a transient notifier failure
    is recoverable on the next scan rather than permanently stuck.

    `dry_run`: when True, this is a read-only preview -- `conn` may be a
    real production database (opened normally, not an isolated throwaway),
    so no mutation may happen: the stale-"open"-item retry pass,
    `mark_classified`, and action_item creation/transition/notification are
    all skipped (a dry run must never mark messages classified, or a real
    run would silently never see them again). Message ids with a positive
    classification are still returned (as a preview of what would be
    alerted on), but `notifier.notify` is never invoked and nothing is
    written to the DB.
    """
    result_ids: list[int] = []

    if not dry_run:
        for stale_item in action_items.find_by_status(conn, "open"):
            if _notify_and_transition(conn, stale_item["id"], notifier):
                result_ids.append(stale_item["id"])

    unclassified = [row for row in messages.find_unclassified(conn) if row["text"]]

    rows_by_room: dict[str, list[sqlite3.Row]] = {}
    for row in unclassified:
        room_rows = rows_by_room.setdefault(row["room_id"], [])
        if len(room_rows) < max_messages_per_room:
            room_rows.append(row)

    for room_id, room_rows in rows_by_room.items():
        expected_ids = {row["id"] for row in room_rows}
        try:
            results = classifier.classify_batch(
                _build_batch_prompt(room_rows, manager_role), expected_ids
            )
        except Exception:
            # A malformed/unparseable batch response must not abort the
            # whole scan -- log and skip this room; its messages stay
            # unclassified and will be retried on the next scan.
            logger.exception(
                "Failed to batch-classify room_id=%s (%d message(s)); skipping this room this scan",
                room_id,
                len(room_rows),
            )
            continue

        if not dry_run:
            messages.mark_classified(
                conn, [row["id"] for row in room_rows], int(time.time() * 1000)
            )

        for row in room_rows:
            result = results.get(row["id"])
            if result is None or not result.is_action_item:
                continue

            if dry_run:
                # Preview only: report the message id, but never persist or push.
                result_ids.append(row["id"])
                continue

            try:
                action_item_id = action_items.create_action_item(
                    conn,
                    message_id=row["id"],
                    room_id=row["room_id"],
                    description=result.description or row["text"],
                    detected_at=row["ts"],
                )
            except Exception:
                # A single malformed message/persistence hiccup must not abort
                # the whole scan -- log and move on to the next message.
                logger.exception(
                    "Failed to create action item for message_id=%s", row["id"]
                )
                continue

            if action_item_id is None:
                # Already has an action item (uniqueness constraint) -- the
                # "open" retry pass above already handles it if still pending.
                continue

            if _notify_and_transition(conn, action_item_id, notifier):
                result_ids.append(action_item_id)

    return result_ids


def _build_batch_prompt(rows: list[sqlite3.Row], manager_role: str = "") -> str:
    """Build the batch-classification prompt for one room's worth of
    messages, each tagged with its `messages.id` (the `message_id` a caller
    must pass through to `action_items.create_action_item` -- see
    `app.repositories.action_items` -- so the response is keyed by that same
    column, not an invented identifier).

    `manager_role` (from `app.config.Settings.manager_role`, set via the
    `jobs.configure` wizard) tells the LLM what kind of manager is reading
    the results, so "needs follow-up" is judged against that role instead
    of a fixed example. This project is used across departments (IT, sales,
    HR, ...), not just IT -- a hardcoded example like "a system malfunction"
    biases the model toward technical-incident framing and under-judges
    e.g. a sales manager's "customer threatening to cancel". When no role
    is configured, fall back to a department-neutral (not IT-specific)
    default.
    """
    lines = "\n".join(f"[message_id={row['id']}] {row['text']}" for row in rows)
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
