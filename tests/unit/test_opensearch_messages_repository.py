"""Unit tests for app.repositories.opensearch_messages.

Uses a local stub shaped like app.opensearch.client.OpenSearchClient (records
calls made, returns canned search results) rather than a real OpenSearch
instance or httpx transport -- the repository layer only needs to know it's
calling `.search(index, query)` / `.update_doc(index, doc_id, partial_doc)`
with the right arguments, not how those methods talk HTTP.
"""

from __future__ import annotations

from app.repositories import opensearch_messages
from app.repositories.opensearch_messages import DEFAULT_INDEX


class StubOpenSearchClient:
    def __init__(self, search_response: dict) -> None:
        self._search_response = search_response
        self.search_calls: list[tuple[str, dict]] = []
        self.update_calls: list[tuple[str, str, dict]] = []

    def search(self, index: str, query: dict) -> dict:
        self.search_calls.append((index, query))
        return self._search_response

    def update_doc(self, index: str, doc_id: str, partial_doc: dict) -> None:
        self.update_calls.append((index, doc_id, partial_doc))


def _make_hit(index: str, doc_id: str, **source_fields) -> dict:
    return {"_index": index, "_id": doc_id, "_source": source_fields}


class TestFindUnclassified:
    def test_query_excludes_classified_and_sorts_by_ts_asc(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        opensearch_messages.find_unclassified(client)

        assert len(client.search_calls) == 1
        index, query = client.search_calls[0]
        assert index == DEFAULT_INDEX
        assert {"exists": {"field": "classified_at"}} in query["query"]["bool"]["must_not"]
        assert query["sort"] == [{"ts": "asc"}]

    def test_no_room_filter_when_room_id_omitted(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        opensearch_messages.find_unclassified(client)

        _, query = client.search_calls[0]
        assert "filter" not in query["query"]["bool"]

    def test_room_filter_applied_when_room_id_given(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        opensearch_messages.find_unclassified(client, room_id="G1")

        _, query = client.search_calls[0]
        assert query["query"]["bool"]["filter"] == [{"term": {"room_id": "G1"}}]

    def test_returns_dicts_with_id_and_index_plus_source_fields(self):
        hit = _make_hit(
            "line-reaper-messages-2026-q3",
            "M1",
            room_id="G1",
            text="hello",
            ts=1000,
            classified_at=None,
        )
        client = StubOpenSearchClient(search_response={"hits": {"hits": [hit]}})

        result = opensearch_messages.find_unclassified(client)

        assert result == [
            {
                "room_id": "G1",
                "text": "hello",
                "ts": 1000,
                "classified_at": None,
                "_id": "M1",
                "_index": "line-reaper-messages-2026-q3",
            }
        ]

    def test_size_and_index_passed_through(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        opensearch_messages.find_unclassified(client, index="custom-index", size=50)

        index, query = client.search_calls[0]
        assert index == "custom-index"
        assert query["size"] == 50


class TestFindByRoomInWindow:
    def test_query_filters_by_room_and_ts_range_and_sorts_asc(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        opensearch_messages.find_by_room_in_window(client, "G1", start=1000, end=2000)

        assert len(client.search_calls) == 1
        index, query = client.search_calls[0]
        assert index == DEFAULT_INDEX
        assert query["query"]["bool"]["filter"] == [
            {"term": {"room_id": "G1"}},
            {"range": {"ts": {"gte": 1000, "lte": 2000}}},
        ]
        assert query["sort"] == [{"ts": "asc"}]

    def test_size_and_index_passed_through(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        opensearch_messages.find_by_room_in_window(
            client, "G1", start=1000, end=2000, index="custom-index", size=50
        )

        index, query = client.search_calls[0]
        assert index == "custom-index"
        assert query["size"] == 50

    def test_returns_dicts_with_id_and_index_plus_source_fields(self):
        hit = _make_hit(
            "line-reaper-messages-2026-q3",
            "M1",
            room_id="G1",
            user_id="U1",
            user_name="Alice",
            text="hello",
            ts=1500,
        )
        client = StubOpenSearchClient(search_response={"hits": {"hits": [hit]}})

        result = opensearch_messages.find_by_room_in_window(client, "G1", start=1000, end=2000)

        assert result == [
            {
                "room_id": "G1",
                "user_id": "U1",
                "user_name": "Alice",
                "text": "hello",
                "ts": 1500,
                "_id": "M1",
                "_index": "line-reaper-messages-2026-q3",
            }
        ]


class TestFindUnextractedFiles:
    def test_query_filters_file_types_and_excludes_extracted_and_sorts_ts_asc(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        opensearch_messages.find_unextracted_files(client)

        assert len(client.search_calls) == 1
        index, query = client.search_calls[0]
        assert index == DEFAULT_INDEX
        assert query["query"]["bool"]["filter"] == [
            {"terms": {"message_type": ["file", "image", "video", "audio"]}}
        ]
        assert query["query"]["bool"]["must_not"] == [{"exists": {"field": "extracted_doc_type"}}]
        assert query["sort"] == [{"ts": "asc"}]

    def test_returns_dicts_with_id_and_index_plus_source_fields(self):
        hit = _make_hit(
            "line-reaper-messages-2026-q3",
            "M1",
            room_id="G1",
            message_type="file",
            file_name="quote.pdf",
            ts=1000,
        )
        client = StubOpenSearchClient(search_response={"hits": {"hits": [hit]}})

        result = opensearch_messages.find_unextracted_files(client)

        assert result == [
            {
                "room_id": "G1",
                "message_type": "file",
                "file_name": "quote.pdf",
                "ts": 1000,
                "_id": "M1",
                "_index": "line-reaper-messages-2026-q3",
            }
        ]

    def test_size_and_index_passed_through(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        opensearch_messages.find_unextracted_files(client, index="custom-index", size=50)

        index, query = client.search_calls[0]
        assert index == "custom-index"
        assert query["size"] == 50


class TestFindTextContext:
    def test_query_filters_room_text_type_and_ts_window_and_sorts_asc(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        opensearch_messages.find_text_context(client, "G1", around_ts=5000, window_ms=1000)

        assert len(client.search_calls) == 1
        index, query = client.search_calls[0]
        assert index == DEFAULT_INDEX
        assert query["query"]["bool"]["filter"] == [
            {"term": {"room_id": "G1"}},
            {"term": {"message_type": "text"}},
            {"range": {"ts": {"gte": 4000, "lte": 6000}}},
        ]
        assert query["sort"] == [{"ts": "asc"}]

    def test_returns_dicts_with_id_and_index_plus_source_fields(self):
        hit = _make_hit(
            "line-reaper-messages-2026-q3",
            "M1",
            room_id="G1",
            message_type="text",
            text="附上A公司的報價單",
            ts=4500,
        )
        client = StubOpenSearchClient(search_response={"hits": {"hits": [hit]}})

        result = opensearch_messages.find_text_context(client, "G1", around_ts=5000, window_ms=1000)

        assert result == [
            {
                "room_id": "G1",
                "message_type": "text",
                "text": "附上A公司的報價單",
                "ts": 4500,
                "_id": "M1",
                "_index": "line-reaper-messages-2026-q3",
            }
        ]

    def test_size_and_index_passed_through(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        opensearch_messages.find_text_context(
            client, "G1", around_ts=5000, window_ms=1000, index="custom-index", size=5
        )

        index, query = client.search_calls[0]
        assert index == "custom-index"
        assert query["size"] == 5


class TestMarkClassified:
    def test_calls_update_doc_once_per_doc_using_each_docs_own_index(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})
        docs = [
            {"_id": "M1", "_index": "line-reaper-messages-2026-q2", "room_id": "G1"},
            {"_id": "M2", "_index": "line-reaper-messages-2026-q3", "room_id": "G1"},
        ]

        opensearch_messages.mark_classified(client, docs, classified_at=5000)

        assert client.update_calls == [
            ("line-reaper-messages-2026-q2", "M1", {"classified_at": 5000}),
            ("line-reaper-messages-2026-q3", "M2", {"classified_at": 5000}),
        ]

    def test_never_uses_the_alias_as_update_target(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})
        docs = [{"_id": "M1", "_index": "line-reaper-messages-2026-q2", "room_id": "G1"}]

        opensearch_messages.mark_classified(client, docs, classified_at=5000)

        used_index = client.update_calls[0][0]
        assert used_index != DEFAULT_INDEX

    def test_noop_on_empty_docs(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        opensearch_messages.mark_classified(client, [], classified_at=5000)

        assert client.update_calls == []
