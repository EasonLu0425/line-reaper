"""Unit tests for app.services.opensearch_summarizer.summarize_room.

Mirrors tests/unit/test_summarizer.py's conventions, but swaps the SQLite
connection + repositories for a stub OpenSearchClient plus monkeypatched
app.repositories.opensearch_messages / opensearch_summaries calls, following
the stub-client style used across the other opensearch_* unit tests.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from app.services import opensearch_summarizer


class StubOpenSearchClient:
    """Never actually used for network calls in these tests -- summarizer
    delegates all OpenSearch access to opensearch_messages/opensearch_summaries,
    which are monkeypatched below. Kept as a distinct object identity so
    assertions can confirm it's threaded through unchanged.
    """


class TestSummarizeRoom:
    def test_summarizes_messages_in_window_and_persists(self, monkeypatch):
        client = StubOpenSearchClient()
        room_messages = [
            {"user_id": "U1", "user_name": "Alice", "text": "let's ship it", "ts": 1500},
        ]
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_messages,
            "find_by_room_in_window",
            MagicMock(return_value=room_messages),
        )
        create_summary_mock = MagicMock()
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_summaries, "create_summary", create_summary_mock
        )
        fake_llm_call = MagicMock(return_value="- Team agreed to ship the release.")

        result = opensearch_summarizer.summarize_room(
            client, "G1", start=1000, end=2000, classifier=fake_llm_call
        )

        assert result == "- Team agreed to ship the release."
        fake_llm_call.assert_called_once()
        create_summary_mock.assert_called_once()
        _, kwargs = create_summary_mock.call_args
        assert kwargs["room_id"] == "G1"
        assert kwargs["period_start"] == 1000
        assert kwargs["period_end"] == 2000
        assert kwargs["summary_text"] == "- Team agreed to ship the release."
        assert isinstance(kwargs["generated_at"], int)

    def test_no_messages_in_window_skips_llm_call_with_placeholder_text(self, monkeypatch):
        client = StubOpenSearchClient()
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_messages,
            "find_by_room_in_window",
            MagicMock(return_value=[]),
        )
        create_summary_mock = MagicMock()
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_summaries, "create_summary", create_summary_mock
        )
        fake_llm_call = MagicMock()

        result = opensearch_summarizer.summarize_room(
            client, "G1", start=1000, end=2000, classifier=fake_llm_call
        )

        assert result == "此區間內無訊息。"
        fake_llm_call.assert_not_called()
        create_summary_mock.assert_called_once()

    def test_non_string_llm_response_is_coerced_to_string(self, monkeypatch):
        client = StubOpenSearchClient()
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_messages,
            "find_by_room_in_window",
            MagicMock(return_value=[{"user_id": "U1", "user_name": None, "text": None, "ts": 1500}]),
        )
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_summaries, "create_summary", MagicMock()
        )
        fake_llm_call = MagicMock(return_value=12345)

        result = opensearch_summarizer.summarize_room(
            client, "G1", start=1000, end=2000, classifier=fake_llm_call
        )

        assert result == "12345"

    def test_persist_false_never_calls_create_summary(self, monkeypatch):
        client = StubOpenSearchClient()
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_messages,
            "find_by_room_in_window",
            MagicMock(return_value=[{"user_id": "U1", "user_name": "Alice", "text": "hi", "ts": 1500}]),
        )
        create_summary_mock = MagicMock()
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_summaries, "create_summary", create_summary_mock
        )
        fake_llm_call = MagicMock(return_value="recap")

        result = opensearch_summarizer.summarize_room(
            client, "G1", start=1000, end=2000, classifier=fake_llm_call, persist=False
        )

        assert result == "recap"
        create_summary_mock.assert_not_called()

    def test_classifier_receives_built_prompt(self, monkeypatch):
        client = StubOpenSearchClient()
        room_messages = [{"user_id": "U1", "user_name": "Alice", "text": "hello", "ts": 1500}]
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_messages,
            "find_by_room_in_window",
            MagicMock(return_value=room_messages),
        )
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_summaries, "create_summary", MagicMock()
        )
        fake_llm_call = MagicMock(return_value="recap")

        opensearch_summarizer.summarize_room(client, "G1", start=1000, end=2000, classifier=fake_llm_call)

        prompt = fake_llm_call.call_args[0][0]
        assert "G1" in prompt
        assert "[Alice] hello" in prompt

    def test_room_name_passed_through_to_create_summary(self, monkeypatch):
        client = StubOpenSearchClient()
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_messages,
            "find_by_room_in_window",
            MagicMock(return_value=[{"user_id": "U1", "user_name": "Alice", "text": "hi", "ts": 1500}]),
        )
        create_summary_mock = MagicMock()
        monkeypatch.setattr(
            opensearch_summarizer.opensearch_summaries, "create_summary", create_summary_mock
        )
        fake_llm_call = MagicMock(return_value="recap")

        opensearch_summarizer.summarize_room(
            client, "G1", start=1000, end=2000, classifier=fake_llm_call, room_name="Team A"
        )

        _, kwargs = create_summary_mock.call_args
        assert kwargs["room_name"] == "Team A"
