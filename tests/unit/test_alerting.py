"""Unit tests for app.services.alerting (RED phase -- expected to FAIL)."""

from unittest.mock import MagicMock, patch

from app.services import alerting


class TestIsCandidate:
    def test_question_mark_is_candidate(self):
        assert alerting.is_candidate("這個要怎麼處理?") is True

    def test_mention_manager_is_candidate(self):
        assert alerting.is_candidate("@主管 請確認一下") is True

    def test_urgent_keyword_is_candidate(self):
        assert alerting.is_candidate("這件事很急件，請盡快處理") is True

    def test_casual_chat_is_not_candidate(self):
        assert alerting.is_candidate("今天天氣真好") is False


class TestScanAndAlert:
    def test_non_candidate_message_never_calls_classifier(self):
        conn = MagicMock()
        mock_classifier = MagicMock()
        mock_notifier = MagicMock()

        with patch(
            "app.services.alerting.messages.find_by_room_in_window",
            return_value=[{"id": 1, "room_id": "G1", "text": "今天天氣真好", "ts": 1000}],
        ):
            alerting.scan_and_alert(conn, window_min=60, classifier=mock_classifier, notifier=mock_notifier)

        mock_classifier.classify.assert_not_called()

    def test_candidate_message_triggers_classifier(self):
        conn = MagicMock()
        mock_classifier = MagicMock()
        mock_notifier = MagicMock()

        with patch(
            "app.services.alerting.messages.find_by_room_in_window",
            return_value=[{"id": 1, "room_id": "G1", "text": "這個要怎麼處理?", "ts": 1000}],
        ):
            alerting.scan_and_alert(conn, window_min=60, classifier=mock_classifier, notifier=mock_notifier)

        mock_classifier.classify.assert_called()
