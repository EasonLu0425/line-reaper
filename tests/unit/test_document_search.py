"""Unit tests for app.services.document_search.

Uses a local stub shaped like app.opensearch.client.OpenSearchClient (records
calls made, returns canned search results per call) rather than a real
OpenSearch instance or httpx transport -- mirrors the stub style already
established in tests/unit/test_opensearch_messages_repository.py.
"""

from __future__ import annotations

import pytest

from app.services import document_search
from app.services.document_search import DEFAULT_INDEX


class StubOpenSearchClient:
    """Returns queued responses in order, one per `.search()` call."""

    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.search_calls: list[tuple[str, dict]] = []

    def search(self, index: str, query: dict) -> dict:
        self.search_calls.append((index, query))
        response = self._responses.pop(0)
        return response


def _make_hit(doc_id: str, **source_fields) -> dict:
    return {"_id": doc_id, "_source": source_fields}


def _hits_response(hits: list[dict]) -> dict:
    return {"hits": {"hits": hits}}


class TestFindFilesNearMention:
    def test_empty_keyword_raises_value_error_and_makes_no_calls(self):
        client = StubOpenSearchClient(responses=[])

        with pytest.raises(ValueError):
            document_search.find_files_near_mention(client, keyword="")

        assert client.search_calls == []

    def test_first_query_searches_text_messages_matching_keyword(self):
        client = StubOpenSearchClient(responses=[_hits_response([])])

        document_search.find_files_near_mention(client, keyword="報價單")

        assert len(client.search_calls) == 1
        index, query = client.search_calls[0]
        assert index == DEFAULT_INDEX
        bool_query = query["query"]["bool"]
        assert {"match": {"text": "報價單"}} in bool_query["must"]
        assert {"term": {"message_type": "text"}} in bool_query["filter"]
        assert query["sort"] == [{"ts": "desc"}]

    def test_no_room_filter_on_first_query_when_room_id_omitted(self):
        client = StubOpenSearchClient(responses=[_hits_response([])])

        document_search.find_files_near_mention(client, keyword="報價單")

        _, query = client.search_calls[0]
        filters = query["query"]["bool"]["filter"]
        assert not any("room_id" in f.get("term", {}) for f in filters)

    def test_room_id_filter_applied_only_to_first_query(self):
        mention_hit = _make_hit("M1", room_id="G1", ts=1000, message_type="text")
        client = StubOpenSearchClient(
            responses=[_hits_response([mention_hit]), _hits_response([])]
        )

        document_search.find_files_near_mention(client, keyword="報價單", room_id="G1")

        assert len(client.search_calls) == 2
        _, mention_query = client.search_calls[0]
        assert {"term": {"room_id": "G1"}} in mention_query["query"]["bool"]["filter"]

        _, file_query = client.search_calls[1]
        file_filters = file_query["query"]["bool"]["filter"]
        # room_id filter is present (mention's own room_id) but that's from
        # step 2 logic, not the caller-supplied filter reused verbatim --
        # verified more precisely in the second-query tests below.
        assert any("room_id" in f.get("term", {}) for f in file_filters)

    def test_second_query_uses_mentions_own_room_id_and_message_type_and_ts_range(self):
        mention_hit = _make_hit("M1", room_id="G1", ts=5000, message_type="text")
        client = StubOpenSearchClient(
            responses=[_hits_response([mention_hit]), _hits_response([])]
        )

        document_search.find_files_near_mention(
            client, keyword="報價單", window_ms=1000
        )

        assert len(client.search_calls) == 2
        _, file_query = client.search_calls[1]
        bool_query = file_query["query"]["bool"]
        assert {"term": {"room_id": "G1"}} in bool_query["filter"]
        assert {"terms": {"message_type": ["file", "image", "video", "audio"]}} in bool_query[
            "filter"
        ]
        range_filter = next(f["range"]["ts"] for f in bool_query["filter"] if "range" in f)
        assert range_filter == {"gte": 4000, "lte": 6000}
        assert file_query["sort"] == [{"ts": "asc"}]

    def test_returns_mention_and_candidate_files_with_ids_merged(self):
        mention_hit = _make_hit(
            "M1", room_id="G1", ts=5000, message_type="text", text="報價單在哪"
        )
        file_hit = _make_hit(
            "F1", room_id="G1", ts=5200, message_type="file", file_name="quote.pdf"
        )
        client = StubOpenSearchClient(
            responses=[_hits_response([mention_hit]), _hits_response([file_hit])]
        )

        result = document_search.find_files_near_mention(client, keyword="報價單")

        assert result == [
            {
                "mention": {
                    "room_id": "G1",
                    "ts": 5000,
                    "message_type": "text",
                    "text": "報價單在哪",
                    "_id": "M1",
                },
                "candidate_files": [
                    {
                        "room_id": "G1",
                        "ts": 5200,
                        "message_type": "file",
                        "file_name": "quote.pdf",
                        "_id": "F1",
                    }
                ],
            }
        ]

    def test_mention_with_zero_nearby_files_still_included_with_empty_list(self):
        mention_hit = _make_hit("M1", room_id="G1", ts=5000, message_type="text")
        client = StubOpenSearchClient(
            responses=[_hits_response([mention_hit]), _hits_response([])]
        )

        result = document_search.find_files_near_mention(client, keyword="報價單")

        assert len(result) == 1
        assert result[0]["candidate_files"] == []

    def test_multiple_mentions_each_trigger_their_own_file_search(self):
        mention_hit_1 = _make_hit("M1", room_id="G1", ts=5000, message_type="text")
        mention_hit_2 = _make_hit("M2", room_id="G2", ts=9000, message_type="text")
        client = StubOpenSearchClient(
            responses=[
                _hits_response([mention_hit_1, mention_hit_2]),
                _hits_response([]),
                _hits_response([]),
            ]
        )

        result = document_search.find_files_near_mention(client, keyword="報價單")

        assert len(client.search_calls) == 3
        assert len(result) == 2
        assert result[0]["mention"]["_id"] == "M1"
        assert result[1]["mention"]["_id"] == "M2"
        # second file query used mention 2's own room_id, not mention 1's
        _, second_file_query = client.search_calls[2]
        assert {"term": {"room_id": "G2"}} in second_file_query["query"]["bool"]["filter"]

    def test_max_mentions_reflected_in_first_query_size(self):
        client = StubOpenSearchClient(responses=[_hits_response([])])

        document_search.find_files_near_mention(client, keyword="報價單", max_mentions=5)

        _, query = client.search_calls[0]
        assert query["size"] == 5

    def test_max_files_per_mention_reflected_in_second_query_size(self):
        mention_hit = _make_hit("M1", room_id="G1", ts=5000, message_type="text")
        client = StubOpenSearchClient(
            responses=[_hits_response([mention_hit]), _hits_response([])]
        )

        document_search.find_files_near_mention(
            client, keyword="報價單", max_files_per_mention=3
        )

        _, file_query = client.search_calls[1]
        assert file_query["size"] == 3

    def test_custom_index_used_for_both_queries(self):
        mention_hit = _make_hit("M1", room_id="G1", ts=5000, message_type="text")
        client = StubOpenSearchClient(
            responses=[_hits_response([mention_hit]), _hits_response([])]
        )

        document_search.find_files_near_mention(
            client, keyword="報價單", index="custom-index"
        )

        assert client.search_calls[0][0] == "custom-index"
        assert client.search_calls[1][0] == "custom-index"
