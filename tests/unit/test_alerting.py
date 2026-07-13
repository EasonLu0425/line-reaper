"""Unit tests for app.services.alerting."""

from unittest.mock import MagicMock, patch

from app.models.domain import ClassifierResult
from app.services import alerting


class TestScanAndAlert:
    def test_message_without_text_never_reaches_classifier(self):
        """Non-text events (e.g. stickers/images) have text=None -- there is
        nothing to classify, so they must be filtered out before the batch
        call, the same way the old keyword prescreen did for empty text.
        """
        conn = MagicMock()
        mock_classifier = MagicMock()
        mock_notifier = MagicMock()

        with patch(
            "app.services.alerting.messages.find_unclassified",
            return_value=[{"id": 1, "room_id": "G1", "text": None, "ts": 1000}],
        ):
            alerting.scan_and_alert(conn, classifier=mock_classifier, notifier=mock_notifier)

        mock_classifier.classify_batch.assert_not_called()

    def test_casual_chat_still_reaches_classifier(self):
        """Unlike the old keyword-prescreen design, a message with no
        question mark / @mention / urgent keyword still gets classified --
        there is no rule-based gate anymore, only the LLM's own judgment.
        """
        conn = MagicMock()
        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            1: ClassifierResult(is_action_item=False, description=None, confidence=0.1)
        }
        mock_notifier = MagicMock()

        with patch(
            "app.services.alerting.messages.find_unclassified",
            return_value=[{"id": 1, "room_id": "G1", "text": "今天天氣真好", "ts": 1000}],
        ):
            alerting.scan_and_alert(conn, classifier=mock_classifier, notifier=mock_notifier)

        mock_classifier.classify_batch.assert_called_once()
        prompt_arg, expected_ids_arg = mock_classifier.classify_batch.call_args[0]
        assert "今天天氣真好" in prompt_arg
        assert expected_ids_arg == {1}

    def test_messages_from_different_rooms_are_classified_in_separate_batches(self):
        conn = MagicMock()
        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {}
        mock_notifier = MagicMock()

        with patch(
            "app.services.alerting.messages.find_unclassified",
            return_value=[
                {"id": 1, "room_id": "G1", "text": "hello from G1", "ts": 1000},
                {"id": 2, "room_id": "G2", "text": "hello from G2", "ts": 1000},
            ],
        ):
            alerting.scan_and_alert(conn, classifier=mock_classifier, notifier=mock_notifier)

        assert mock_classifier.classify_batch.call_count == 2
        called_expected_ids = {
            call.args[1] and frozenset(call.args[1])
            for call in mock_classifier.classify_batch.call_args_list
        }
        assert called_expected_ids == {frozenset({1}), frozenset({2})}

    def test_backlog_is_capped_per_room_oldest_first(self):
        """After an extended outage, a room could have a large backlog of
        never-classified messages -- max_messages_per_room caps how many go
        into a single batch call (oldest first, per
        messages.find_unclassified's ordering), so the rest wait for a
        later scan instead of flooding one LLM call.
        """
        conn = MagicMock()
        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            1: ClassifierResult(is_action_item=False, description=None, confidence=0.1),
            2: ClassifierResult(is_action_item=False, description=None, confidence=0.1),
        }
        mock_notifier = MagicMock()

        with patch(
            "app.services.alerting.messages.find_unclassified",
            return_value=[
                {"id": 1, "room_id": "G1", "text": "oldest", "ts": 1000},
                {"id": 2, "room_id": "G1", "text": "middle", "ts": 2000},
                {"id": 3, "room_id": "G1", "text": "newest", "ts": 3000},
            ],
        ):
            alerting.scan_and_alert(
                conn, classifier=mock_classifier, notifier=mock_notifier, max_messages_per_room=2
            )

        mock_classifier.classify_batch.assert_called_once()
        _, expected_ids_arg = mock_classifier.classify_batch.call_args[0]
        assert expected_ids_arg == {1, 2}
