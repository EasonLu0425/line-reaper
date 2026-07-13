"""Alerting service: rule-based prescreen + LLM classification + action_items state machine."""

from __future__ import annotations

import logging
import sqlite3
import time
from typing import Any

from app.repositories import action_items, messages

logger = logging.getLogger(__name__)

_URGENT_KEYWORDS = ("急件", "緊急", "asap", "urgent")
_MANAGER_MENTIONS = ("@主管", "@manager", "@boss")
_QUESTION_MARKS = ("?", "？")  # ASCII "?" and full-width "？"


def is_candidate(text: str) -> bool:
    """Cheap rule-based prescreen: question marks, @mentions of the manager,
    or urgent keywords mark a message as an alerting candidate.

    Only candidates should ever reach the (expensive) LLM classifier.
    """
    if not text:
        return False

    if any(mark in text for mark in _QUESTION_MARKS):
        return True

    lowered = text.lower()

    if any(mention in lowered for mention in _MANAGER_MENTIONS):
        return True

    if any(keyword in lowered for keyword in _URGENT_KEYWORDS):
        return True

    return False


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


def scan_and_alert(
    conn: sqlite3.Connection,
    window_min: int,
    classifier: Any,
    notifier: Any,
    dry_run: bool = False,
) -> list[int]:
    """Scan the recent window, run non-candidates through no LLM call, and
    for candidates call `classifier.classify` then advance the action_items
    state machine + `notifier` on a positive result.

    Also retries any pre-existing "open" action items first (created on a
    previous run whose LINE push failed), so a transient notifier failure
    is recoverable on the next scan rather than permanently stuck.

    `dry_run`: when True, this is a read-only preview -- `conn` may be a
    real production database (opened normally, not an isolated throwaway),
    so no mutation may happen: the stale-"open"-item retry pass and
    action_item creation/transition/notification are all skipped. Message
    ids that pass the rule-based prescreen *and* a positive classification
    are still returned (as a preview of what would be alerted on), but
    `notifier.notify` is never invoked and nothing is written to the DB.
    """
    result_ids: list[int] = []

    if not dry_run:
        for stale_item in action_items.find_by_status(conn, "open"):
            if _notify_and_transition(conn, stale_item["id"], notifier):
                result_ids.append(stale_item["id"])

    now_ms = int(time.time() * 1000)
    start = now_ms - window_min * 60 * 1000

    recent_messages = messages.find_by_room_in_window(conn, None, start, now_ms)

    for row in recent_messages:
        text = row["text"]
        if not is_candidate(text):
            continue

        result = classifier.classify(_build_prompt(text))
        if not result.is_action_item:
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
                description=result.description or text,
                detected_at=row["ts"],
            )
        except Exception:
            # A single malformed message/persistence hiccup must not abort
            # the whole scan -- log and move on to the next candidate.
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


def _build_prompt(text: str) -> str:
    return (
        "Determine whether the following chat message represents an action "
        "item that a manager needs to follow up on. Respond with JSON only: "
        '{"is_action_item": bool, "description": str|null, "confidence": float}. '
        "If is_action_item is true, write description in Traditional Chinese "
        "(繁體中文), matching the language of the original message.\n\n"
        f"Message: {text}"
    )
