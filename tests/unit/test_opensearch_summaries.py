"""Unit tests for app.repositories.opensearch_summaries.

Uses a local stub shaped like app.opensearch.client.OpenSearchClient (records
calls made to .index_doc), same style as the other opensearch repository
tests.
"""

from __future__ import annotations

from app.repositories import opensearch_summaries


class StubOpenSearchClient:
    def __init__(self) -> None:
        self.index_doc_calls: list[tuple[str, str, dict]] = []

    def index_doc(self, index: str, doc_id: str, body: dict) -> None:
        self.index_doc_calls.append((index, doc_id, body))


class TestCreateSummary:
    def test_writes_doc_with_expected_id_and_body(self):
        client = StubOpenSearchClient()

        opensearch_summaries.create_summary(
            client,
            room_id="G1",
            period_start=1000,
            period_end=2000,
            summary_text="recap text",
            generated_at=3000,
            room_name="Team A",
        )

        assert len(client.index_doc_calls) == 1
        index, doc_id, body = client.index_doc_calls[0]
        assert index == "line-reaper-summaries"
        assert doc_id == "G1:1000:2000"
        assert body == {
            "room_id": "G1",
            "room_name": "Team A",
            "period_start": 1000,
            "period_end": 2000,
            "summary_text": "recap text",
            "generated_at": 3000,
        }

    def test_defaults_room_name_to_empty_string(self):
        client = StubOpenSearchClient()

        opensearch_summaries.create_summary(
            client,
            room_id="G1",
            period_start=1000,
            period_end=2000,
            summary_text="recap text",
            generated_at=3000,
        )

        _, _, body = client.index_doc_calls[0]
        assert body["room_name"] == ""

    def test_custom_index_passed_through(self):
        client = StubOpenSearchClient()

        opensearch_summaries.create_summary(
            client,
            room_id="G1",
            period_start=1000,
            period_end=2000,
            summary_text="recap text",
            generated_at=3000,
            index="custom-summaries-index",
        )

        index, _, _ = client.index_doc_calls[0]
        assert index == "custom-summaries-index"
