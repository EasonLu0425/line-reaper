"""Notifier service: compose push content and provide the notifier
implementations used by the OpenSearch-based CLI jobs.

Exercised indirectly by `app.services.opensearch_alerting.scan_and_alert`
via the `Notifier` adapter, and directly by `jobs.run_alert_scan_opensearch`
/ `jobs.run_daily_summary_opensearch`, which construct `Notifier` /
`NullNotifier` / `NoManagerNotifier` themselves using
`app.services.manager_lookup.resolve_manager_user_id` to resolve the
manager's LINE user id (no persisted manager repository involved).
"""

from __future__ import annotations

from typing import Any


def format_action_items_message(action_items: list[dict[str, Any]]) -> str:
    """Compose one push message body summarizing every action item in a
    scan pass, instead of one push per item -- a room with several
    action items in the same scan used to trigger a separate LINE push
    per item, flooding the manager with back-to-back messages.

    Prefers the human-readable `room_name` (see
    `app.services.alerting._attach_room_names`) when present, falling
    back to the raw `room_id` (LINE groupId) when no name is on record.
    """
    parts = [f"[待辦事項提醒] 共 {len(action_items)} 件待辦事項"]
    for action_item in action_items:
        room_name = action_item["room_name"] if "room_name" in action_item.keys() else None
        room_id = action_item["room_id"] if "room_id" in action_item.keys() else None
        room_label = room_name or room_id
        description = action_item["description"] if "description" in action_item.keys() else ""
        parts.append(f"\n聊天室: {room_label}\n內容: {description}")
    return "\n".join(parts)


LINE_TEXT_MESSAGE_MAX_LENGTH = 5000


def chunk_action_items_for_push(
    action_items: list[dict[str, Any]], max_length: int = LINE_TEXT_MESSAGE_MAX_LENGTH
) -> list[list[dict[str, Any]]]:
    """Split `action_items` into groups whose formatted push text (see
    `format_action_items_message`) each stay within LINE's per-message
    character limit.

    A backlog after an extended outage can span far more items than fit
    in one LINE TextMessage (max 5000 characters) -- pushing them all as
    a single unbounded message would make `client.push_text` raise on
    every scan, and `app.services.alerting`'s retry pass would keep
    re-collecting the exact same oversized batch forever (a permanent
    notification black hole instead of a transient, retryable failure).
    Splitting into size-bounded chunks means only the chunk that is
    still too large keeps failing, while the rest go through normally.

    Grouping is greedy: items are appended to the current chunk until
    adding the next one would exceed `max_length`, at which point a new
    chunk starts. A single item whose own formatted entry already
    exceeds `max_length` still gets its own (still over-length) chunk --
    that item's push may still fail, but it no longer blocks every other
    item in the same scan.
    """
    if not action_items:
        return []

    chunks: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for action_item in action_items:
        candidate = current + [action_item]
        if current and len(format_action_items_message(candidate)) > max_length:
            chunks.append(current)
            current = [action_item]
        else:
            current = candidate
    chunks.append(current)
    return chunks


def notify_manager_action_items(
    client: Any, manager_user_id: str, action_items: list[dict[str, Any]]
) -> None:
    """Push a single formatted alert covering `action_items` to the manager."""
    text = format_action_items_message(action_items)
    client.push_text(manager_user_id, text)


def format_daily_summary_message(date: str, room_summaries: list[dict[str, Any]]) -> str:
    """Compose the push message body for a daily-summary digest.

    Prefers `entry['room_name']` when present/non-empty (see
    `app.repositories.opensearch_rooms.get_room_name`), falling back to the
    raw `room_id` -- same fallback pattern as `format_action_items_message`.
    """
    if not room_summaries:
        return f"[每日摘要 {date}]\n今天沒有房間需要摘要。"

    parts = [f"[每日摘要 {date}]"]
    for entry in room_summaries:
        room_label = entry.get("room_name") or entry["room_id"]
        parts.append(f"\n聊天室: {room_label}\n{entry['summary']}")
    return "\n".join(parts)


def notify_manager_daily_summary(
    client: Any, manager_user_id: str, date: str, room_summaries: list[dict[str, Any]]
) -> None:
    """Push a formatted daily-summary digest to the manager via `client`."""
    text = format_daily_summary_message(date, room_summaries)
    client.push_text(manager_user_id, text)


class Notifier:
    """Adapter exposing `.notify_batch(action_items)` / `.notify_daily_summary(...)`.

    Bridges the generic `notifier` dependency expected by
    `app.services.alerting.scan_and_alert` (and `jobs.run_daily_summary`)
    to the concrete LINE push call, resolving the manager's user id once
    at construction time.
    """

    def __init__(self, client: Any, manager_user_id: str) -> None:
        self._client = client
        self._manager_user_id = manager_user_id

    def notify_batch(self, action_items: list[dict[str, Any]]) -> None:
        notify_manager_action_items(self._client, self._manager_user_id, action_items)

    def notify_daily_summary(self, date: str, room_summaries: list[dict[str, Any]]) -> None:
        notify_manager_daily_summary(self._client, self._manager_user_id, date, room_summaries)


class NullNotifier:
    """No-op notifier used for --dry-run: never pushes, never raises.

    Callers should generally avoid invoking `.notify*` at all during a dry
    run (so the "no real push happens" guarantee doesn't depend on this
    class alone), but it is kept safely inert as a defensive fallback.
    """

    def notify_batch(self, action_items: list[Any]) -> None:
        return None

    def notify_daily_summary(self, date: str, room_summaries: list[dict[str, Any]]) -> None:
        return None


class NoManagerRegisteredError(RuntimeError):
    """Raised by NoManagerNotifier to signal there is nobody to notify."""


class NoManagerNotifier:
    """Used when no manager_profile is registered yet.

    Raises (rather than succeeding silently) so a missing manager can
    never be mistaken for a successful push -- e.g.
    `app.services.alerting._notify_and_transition_batch`'s except-based
    retry logic correctly leaves the action items "open" (instead of
    marking them "notified" without an actual push ever happening) when
    this fires.
    """

    def notify_batch(self, action_items: list[Any]) -> None:
        raise NoManagerRegisteredError(
            "No manager registered in manager_profile; cannot push action-item alert"
        )

    def notify_daily_summary(self, date: str, room_summaries: list[dict[str, Any]]) -> None:
        raise NoManagerRegisteredError(
            "No manager registered in manager_profile; cannot push daily summary"
        )
