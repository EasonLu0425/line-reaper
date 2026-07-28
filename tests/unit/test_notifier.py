"""Unit tests for app.services.notifier.

Added to close a coverage gap: notifier.py had no direct test (per its own
docstring, it is only exercised indirectly today).
"""

from unittest.mock import MagicMock

from app.services.notifier import (
    Notifier,
    chunk_action_items_for_push,
    format_action_items_message,
    format_daily_summary_message,
    notify_manager_action_items,
    notify_manager_daily_summary,
)


class TestFormatActionItemsMessage:
    def test_includes_room_and_description(self):
        text = format_action_items_message([{"room_id": "G1", "description": "reply to client"}])

        assert "G1" in text
        assert "reply to client" in text

    def test_missing_description_defaults_to_empty_string(self):
        text = format_action_items_message([{"room_id": "G1"}])

        assert "G1" in text

    def test_multiple_items_are_folded_into_one_message(self):
        text = format_action_items_message(
            [
                {"room_id": "G1", "description": "reply to client"},
                {"room_id": "G2", "description": "restart the printer"},
            ]
        )

        assert "G1" in text
        assert "reply to client" in text
        assert "G2" in text
        assert "restart the printer" in text
        assert "2" in text

    def test_prefers_room_name_over_room_id_when_present(self):
        text = format_action_items_message(
            [{"room_id": "G1", "room_name": "Team A", "description": "reply to client"}]
        )

        assert "Team A" in text
        assert "G1" not in text

    def test_falls_back_to_room_id_when_room_name_is_none(self):
        text = format_action_items_message(
            [{"room_id": "G1", "room_name": None, "description": "reply to client"}]
        )

        assert "G1" in text


class TestNotifyManagerActionItems:
    def test_pushes_one_formatted_text_covering_all_items(self):
        fake_client = MagicMock()
        action_items = [
            {"room_id": "G1", "description": "reply to client"},
            {"room_id": "G2", "description": "restart the printer"},
        ]

        notify_manager_action_items(fake_client, "U999", action_items)

        fake_client.push_text.assert_called_once()
        args, _kwargs = fake_client.push_text.call_args
        assert args[0] == "U999"
        assert "reply to client" in args[1]
        assert "restart the printer" in args[1]


class TestNotifierAdapter:
    def test_notify_batch_delegates_to_notify_manager_action_items_with_bound_manager_id(self):
        fake_client = MagicMock()
        notifier = Notifier(fake_client, "U999")
        action_items = [{"room_id": "G1", "description": "follow up"}]

        notifier.notify_batch(action_items)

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


class TestChunkActionItemsForPush:
    def test_empty_list_returns_no_chunks(self):
        assert chunk_action_items_for_push([]) == []

    def test_small_batch_stays_in_a_single_chunk(self):
        items = [
            {"room_id": "G1", "description": "a"},
            {"room_id": "G2", "description": "b"},
        ]

        chunks = chunk_action_items_for_push(items)

        assert chunks == [items]

    def test_splits_into_multiple_chunks_once_max_length_is_exceeded(self):
        """A backlog large enough that formatting it as one message would
        exceed LINE's per-message character limit must be split, so a
        push failure due to size never blocks the whole backlog forever.
        """
        items = [{"room_id": "G1", "description": "x" * 30} for _ in range(10)]

        chunks = chunk_action_items_for_push(items, max_length=100)

        assert len(chunks) > 1
        assert sum(len(chunk) for chunk in chunks) == len(items)
        for chunk in chunks:
            assert len(format_action_items_message(chunk)) <= 100 or len(chunk) == 1

    def test_a_single_oversized_item_still_gets_its_own_chunk(self):
        """An item whose own formatted entry already exceeds max_length must
        not be dropped or merged -- it gets a (still over-length) chunk of
        its own so its push failure doesn't drag other items down with it.
        """
        items = [{"room_id": "G1", "description": "x" * 500}]

        chunks = chunk_action_items_for_push(items, max_length=50)

        assert chunks == [items]
