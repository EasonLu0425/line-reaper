"""Unit tests for app.repositories.opensearch_rooms.

Uses a local stub shaped like app.opensearch.client.OpenSearchClient (records
calls made, returns canned search results), same style as
tests/unit/test_opensearch_messages_repository.py.
"""

from __future__ import annotations

from app.repositories import opensearch_rooms


class StubOpenSearchClient:
    def __init__(self, search_response: dict) -> None:
        self._search_response = search_response
        self.search_calls: list[tuple[str, dict]] = []

    def search(self, index: str, query: dict) -> dict:
        self.search_calls.append((index, query))
        return self._search_response


def _agg_response(buckets: list[dict]) -> dict:
    return {"aggregations": {"active_rooms": {"buckets": buckets}}}


class TestListActiveRoomIds:
    def test_query_shape_without_since_ms(self):
        client = StubOpenSearchClient(search_response=_agg_response([]))

        opensearch_rooms.list_active_room_ids(client)

        assert len(client.search_calls) == 1
        index, query = client.search_calls[0]
        assert index == "line-reaper-messages"
        assert query == {
            "size": 0,
            "aggs": {"active_rooms": {"terms": {"field": "room_id", "size": 1000}}},
        }
        assert "query" not in query

    def test_query_shape_with_since_ms(self):
        client = StubOpenSearchClient(search_response=_agg_response([]))

        opensearch_rooms.list_active_room_ids(client, since_ms=5000)

        _, query = client.search_calls[0]
        assert query["query"] == {"range": {"ts": {"gte": 5000}}}

    def test_size_and_index_passed_through(self):
        client = StubOpenSearchClient(search_response=_agg_response([]))

        opensearch_rooms.list_active_room_ids(client, index="custom-index", size=50)

        index, query = client.search_calls[0]
        assert index == "custom-index"
        assert query["aggs"]["active_rooms"]["terms"]["size"] == 50

    def test_extracts_room_ids_from_buckets(self):
        client = StubOpenSearchClient(
            search_response=_agg_response([{"key": "G1", "doc_count": 3}, {"key": "G2", "doc_count": 1}])
        )

        result = opensearch_rooms.list_active_room_ids(client)

        assert result == ["G1", "G2"]

    def test_empty_buckets_returns_empty_list(self):
        client = StubOpenSearchClient(search_response=_agg_response([]))

        result = opensearch_rooms.list_active_room_ids(client)

        assert result == []


def _hits_response(hits: list[dict]) -> dict:
    return {"hits": {"hits": hits}}


class TestGetRoomName:
    def test_query_shape(self):
        client = StubOpenSearchClient(search_response=_hits_response([]))

        opensearch_rooms.get_room_name(client, "G1")

        index, query = client.search_calls[0]
        assert index == "line-reaper-messages"
        assert query["size"] == 1
        assert query["sort"] == [{"ts": "desc"}]
        filters = query["query"]["bool"]["filter"]
        assert {"term": {"room_id": "G1"}} in filters
        assert {"exists": {"field": "room_name"}} in filters
        assert query["query"]["bool"]["must_not"] == [{"term": {"room_name": ""}}]

    def test_returns_room_name_from_hit(self):
        client = StubOpenSearchClient(
            search_response=_hits_response([{"_source": {"room_name": "Team A"}}])
        )

        result = opensearch_rooms.get_room_name(client, "G1")

        assert result == "Team A"

    def test_no_hits_returns_empty_string(self):
        client = StubOpenSearchClient(search_response=_hits_response([]))

        result = opensearch_rooms.get_room_name(client, "G1")

        assert result == ""
