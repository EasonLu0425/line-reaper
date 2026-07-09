"""Unit tests for app.services.notifier.

Added to close a coverage gap: notifier.py had no direct test (per its own
docstring, it is only exercised indirectly today).
"""

from unittest.mock import MagicMock

from app.services.notifier import (
    Notifier,
    format_action_item_message,
    format_daily_summary_message,
    notify_manager,
    notify_manager_daily_summary,
)


class TestFormatActionItemMessage:
    def test_includes_room_and_description(self):
        action_item = {"room_id": "G1", "description": "reply to client"}

        text = format_action_item_message(action_item)

        assert "G1" in text
        assert "reply to client" in text

    def test_missing_description_defaults_to_empty_string(self):
        action_item = {"room_id": "G1"}

        text = format_action_item_message(action_item)

        assert "G1" in text


class TestNotifyManager:
    def test_pushes_formatted_text_to_manager(self):
        fake_client = MagicMock()
        action_item = {"room_id": "G1", "description": "reply to client"}

        notify_manager(fake_client, "U999", action_item)

        fake_client.push_text.assert_called_once()
        args, _kwargs = fake_client.push_text.call_args
        assert args[0] == "U999"
        assert "reply to client" in args[1]


class TestNotifierAdapter:
    def test_notify_delegates_to_notify_manager_with_bound_manager_id(self):
        fake_client = MagicMock()
        notifier = Notifier(fake_client, "U999")
        action_item = {"room_id": "G1", "description": "follow up"}

        notifier.notify(action_item)

        fake_client.push_text.assert_called_once()
        args, _kwargs = fake_client.push_text.call_args
        assert args[0] == "U999"

    def test_notify_daily_summary_delegates_with_bound_manager_id(self):
        fake_client = MagicMock()
        notifier = Notifier(fake_client, "U999")

        notifier.notify_daily_summary("2026-07-08", [{"room_id": "G1", "summary": "did stuff"}])

        fake_client.push_text.assert_called_once()
        args, _kwargs = fake_client.push_text.call_args
        assert args[0] == "U999"
        assert "did stuff" in args[1]


class TestFormatDailySummaryMessage:
    def test_includes_each_room_and_summary(self):
        text = format_daily_summary_message(
            "2026-07-08",
            [
                {"room_id": "G1", "summary": "shipped the release"},
                {"room_id": "G2", "summary": "no notable activity"},
            ],
        )

        assert "2026-07-08" in text
        assert "G1" in text
        assert "shipped the release" in text
        assert "G2" in text
        assert "no notable activity" in text

    def test_empty_room_summaries_still_produces_a_message(self):
        text = format_daily_summary_message("2026-07-08", [])

        assert "2026-07-08" in text
        assert len(text) > 0


class TestNotifyManagerDailySummary:
    def test_pushes_formatted_digest_to_manager(self):
        fake_client = MagicMock()

        notify_manager_daily_summary(
            fake_client, "U999", "2026-07-08", [{"room_id": "G1", "summary": "did stuff"}]
        )

        fake_client.push_text.assert_called_once()
        args, _kwargs = fake_client.push_text.call_args
        assert args[0] == "U999"
        assert "did stuff" in args[1]
