"""Notifier service: compose push content, call app.line.client, and decide
which notifier implementation a CLI job should use.

Exercised indirectly by `app.services.alerting.scan_and_alert` via the
`Notifier` adapter, and directly by `jobs.run_alert_scan` /
`jobs.run_daily_summary` via `build_notifier`.
"""

from __future__ import annotations

import logging
from typing import Any

from app.line.client import LineClient
from app.repositories import manager as manager_repo

logger = logging.getLogger(__name__)


def format_action_item_message(action_item: dict[str, Any]) -> str:
    """Compose the push message body for a single action item."""
    room_id = action_item["room_id"] if "room_id" in action_item.keys() else None
    description = action_item["description"] if "description" in action_item.keys() else ""
    return f"[待辦事項提醒]\n聊天室: {room_id}\n內容: {description}"


def notify_manager(client: Any, manager_user_id: str, action_item: dict[str, Any]) -> None:
    """Push a formatted action-item alert to the manager via `client`."""
    text = format_action_item_message(action_item)
    client.push_text(manager_user_id, text)


def format_daily_summary_message(date: str, room_summaries: list[dict[str, Any]]) -> str:
    """Compose the push message body for a daily-summary digest."""
    if not room_summaries:
        return f"[每日摘要 {date}]\n今天沒有房間需要摘要。"

    parts = [f"[每日摘要 {date}]"]
    for entry in room_summaries:
        parts.append(f"\n聊天室: {entry['room_id']}\n{entry['summary']}")
    return "\n".join(parts)


def notify_manager_daily_summary(
    client: Any, manager_user_id: str, date: str, room_summaries: list[dict[str, Any]]
) -> None:
    """Push a formatted daily-summary digest to the manager via `client`."""
    text = format_daily_summary_message(date, room_summaries)
    client.push_text(manager_user_id, text)


class Notifier:
    """Adapter exposing `.notify(action_item)` / `.notify_daily_summary(...)`.

    Bridges the generic `notifier` dependency expected by
    `app.services.alerting.scan_and_alert` (and `jobs.run_daily_summary`)
    to the concrete LINE push call, resolving the manager's user id once
    at construction time.
    """

    def __init__(self, client: Any, manager_user_id: str) -> None:
        self._client = client
        self._manager_user_id = manager_user_id

    def notify(self, action_item: dict[str, Any]) -> None:
        notify_manager(self._client, self._manager_user_id, action_item)

    def notify_daily_summary(self, date: str, room_summaries: list[dict[str, Any]]) -> None:
        notify_manager_daily_summary(self._client, self._manager_user_id, date, room_summaries)


class NullNotifier:
    """No-op notifier used for --dry-run: never pushes, never raises.

    Callers should generally avoid invoking `.notify*` at all during a dry
    run (so the "no real push happens" guarantee doesn't depend on this
    class alone), but it is kept safely inert as a defensive fallback.
    """

    def notify(self, action_item: Any) -> None:
        return None

    def notify_daily_summary(self, date: str, room_summaries: list[dict[str, Any]]) -> None:
        return None


class NoManagerRegisteredError(RuntimeError):
    """Raised by NoManagerNotifier to signal there is nobody to notify."""


class NoManagerNotifier:
    """Used when no manager_profile is registered yet.

    Raises (rather than succeeding silently) so a missing manager can
    never be mistaken for a successful push -- e.g.
    `app.services.alerting._notify_and_transition`'s except-based retry
    logic correctly leaves the action item "open" (instead of marking it
    "notified" without an actual push ever happening) when this fires.
    """

    def notify(self, action_item: Any) -> None:
        raise NoManagerRegisteredError(
            "No manager registered in manager_profile; cannot push action-item alert"
        )

    def notify_daily_summary(self, date: str, room_summaries: list[dict[str, Any]]) -> None:
        raise NoManagerRegisteredError(
            "No manager registered in manager_profile; cannot push daily summary"
        )


def build_notifier(conn: Any, settings: Any, dry_run: bool) -> Any:
    """Shared notifier-construction policy used by both CLI jobs.

    - `dry_run=True` -> `NullNotifier` (never pushes; callers should also
      avoid invoking notify at all in dry-run where practical).
    - No manager registered -> `NoManagerNotifier` (raises on notify*, so
      it is never mistaken for a successful push).
    - Otherwise -> `Notifier` bound to the most recently registered
      manager and a `LineClient` built from
      `settings.line_channel_access_token`.
    """
    if dry_run:
        return NullNotifier()

    managers = manager_repo.list_managers(conn)
    if not managers:
        logger.error(
            "No manager registered in manager_profile; notifications cannot be pushed "
            "until a manager follows the LINE bot"
        )
        return NoManagerNotifier()

    client = LineClient(settings.line_channel_access_token)
    return Notifier(client, managers[0]["line_user_id"])
