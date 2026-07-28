"""Unit tests for app.services.manager_lookup.

Uses a local stub shaped like app.opensearch.client.OpenSearchClient (records
calls made, returns canned search results), following the same style as
tests/unit/test_opensearch_messages_repository.py.
"""

from __future__ import annotations

import json

from app.config import Settings
from app.services import manager_lookup


class StubOpenSearchClient:
    def __init__(self, search_response: dict) -> None:
        self._search_response = search_response
        self.search_calls: list[tuple[str, dict]] = []

    def search(self, index: str, query: dict) -> dict:
        self.search_calls.append((index, query))
        return self._search_response

    def update_doc(self, index: str, doc_id: str, partial_doc: dict) -> None:
        raise AssertionError("manager_lookup must never write")


def _make_hit(user_id: str, text: str) -> dict:
    return {"_source": {"user_id": user_id, "text": text, "source_type": "user", "message_type": "text"}}


class TestFindRegisteredManagerUserId:
    def test_empty_secret_returns_none_and_issues_no_query(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        result = manager_lookup.find_registered_manager_user_id(client, secret="")

        assert result is None
        assert client.search_calls == []

    def test_matching_hit_returns_its_user_id(self):
        hit = _make_hit("U1", "shagalaga")
        client = StubOpenSearchClient(search_response={"hits": {"hits": [hit]}})

        result = manager_lookup.find_registered_manager_user_id(client, secret="shagalaga")

        assert result == "U1"

    def test_query_filters_on_source_type_user_and_message_type_text(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        manager_lookup.find_registered_manager_user_id(client, secret="shagalaga")

        assert len(client.search_calls) == 1
        index, query = client.search_calls[0]
        assert index == manager_lookup.DEFAULT_INDEX
        filters = query["query"]["bool"]["filter"]
        assert {"term": {"source_type": "user"}} in filters
        assert {"term": {"message_type": "text"}} in filters
        assert query["sort"] == [{"ts": "desc"}]

    def test_similar_but_not_identical_text_is_rejected(self):
        hit = _make_hit("U1", "shagalaga ")  # trailing space -- not an exact match
        client = StubOpenSearchClient(search_response={"hits": {"hits": [hit]}})

        result = manager_lookup.find_registered_manager_user_id(client, secret="shagalaga")

        assert result is None

    def test_substring_match_is_rejected(self):
        hit = _make_hit("U1", "shagalaga123")
        client = StubOpenSearchClient(search_response={"hits": {"hits": [hit]}})

        result = manager_lookup.find_registered_manager_user_id(client, secret="shagalaga")

        assert result is None

    def test_only_one_of_multiple_hits_matches(self):
        hits = [
            _make_hit("U1", "not it"),
            _make_hit("U2", "shagalaga"),
            _make_hit("U3", "also not it"),
        ]
        client = StubOpenSearchClient(search_response={"hits": {"hits": hits}})

        result = manager_lookup.find_registered_manager_user_id(client, secret="shagalaga")

        assert result == "U2"

    def test_hit_with_none_text_does_not_match_and_does_not_raise(self):
        hit = {"_source": {"user_id": "U1", "text": None}}
        client = StubOpenSearchClient(search_response={"hits": {"hits": [hit]}})

        result = manager_lookup.find_registered_manager_user_id(client, secret="shagalaga")

        assert result is None

    def test_no_hits_returns_none(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        result = manager_lookup.find_registered_manager_user_id(client, secret="shagalaga")

        assert result is None

    def test_size_passed_through(self):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})

        manager_lookup.find_registered_manager_user_id(client, secret="shagalaga", size=50)

        _, query = client.search_calls[0]
        assert query["size"] == 50


class TestResolveManagerUserId:
    def test_short_circuits_to_configured_user_id_without_querying(self, tmp_path):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})
        settings = Settings(manager_line_user_id="U_CONFIGURED")
        state_path = tmp_path / "state.json"

        result = manager_lookup.resolve_manager_user_id(client, settings, state_path=state_path)

        assert result == "U_CONFIGURED"
        assert client.search_calls == []
        assert not state_path.exists()

    def test_falls_back_to_opensearch_lookup_when_unset_and_uncached(self, tmp_path):
        hit = _make_hit("U1", "shagalaga")
        client = StubOpenSearchClient(search_response={"hits": {"hits": [hit]}})
        settings = Settings(manager_line_user_id="", manager_registration_secret="shagalaga")
        state_path = tmp_path / "state.json"

        result = manager_lookup.resolve_manager_user_id(client, settings, state_path=state_path)

        assert result == "U1"
        assert len(client.search_calls) == 1

    def test_successful_discovery_is_cached_to_state_path(self, tmp_path):
        hit = _make_hit("U1", "shagalaga")
        client = StubOpenSearchClient(search_response={"hits": {"hits": [hit]}})
        settings = Settings(manager_line_user_id="", manager_registration_secret="shagalaga")
        state_path = tmp_path / "state.json"

        manager_lookup.resolve_manager_user_id(client, settings, state_path=state_path)

        assert json.loads(state_path.read_text()) == {"manager_user_id": "U1"}

    def test_cached_state_short_circuits_without_querying(self, tmp_path):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})
        settings = Settings(manager_line_user_id="", manager_registration_secret="shagalaga")
        state_path = tmp_path / "state.json"
        state_path.write_text(json.dumps({"manager_user_id": "U_CACHED"}))

        result = manager_lookup.resolve_manager_user_id(client, settings, state_path=state_path)

        assert result == "U_CACHED"
        assert client.search_calls == []

    def test_failed_discovery_is_not_cached(self, tmp_path):
        client = StubOpenSearchClient(search_response={"hits": {"hits": []}})
        settings = Settings(manager_line_user_id="", manager_registration_secret="shagalaga")
        state_path = tmp_path / "state.json"

        result = manager_lookup.resolve_manager_user_id(client, settings, state_path=state_path)

        assert result is None
        assert not state_path.exists()

    def test_malformed_cache_file_falls_back_to_query(self, tmp_path):
        hit = _make_hit("U1", "shagalaga")
        client = StubOpenSearchClient(search_response={"hits": {"hits": [hit]}})
        settings = Settings(manager_line_user_id="", manager_registration_secret="shagalaga")
        state_path = tmp_path / "state.json"
        state_path.write_text("not valid json{{{")

        result = manager_lookup.resolve_manager_user_id(client, settings, state_path=state_path)

        assert result == "U1"
        assert len(client.search_calls) == 1
