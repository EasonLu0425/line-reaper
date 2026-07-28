"""Unit tests for app.opensearch.client.OpenSearchClient.

Uses httpx.MockTransport to avoid any real network call -- no new
dependency needed since httpx is already a project dependency.
"""

import httpx
import pytest

from app.opensearch.client import OpenSearchClient


def _install_mock_transport(client: OpenSearchClient, handler) -> list:
    """Swap the real transport of an already-constructed OpenSearchClient
    for a MockTransport, keeping whatever auth the constructor configured
    (so auth-header assertions still exercise real constructor behavior).
    """
    captured_requests: list = []

    def recording_handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return handler(request)

    client._client._transport = httpx.MockTransport(recording_handler)
    return captured_requests


class TestSearch:
    def test_posts_query_to_search_endpoint_and_returns_json(self):
        client = OpenSearchClient(base_url="http://opensearch:9200")
        captured = _install_mock_transport(
            client, lambda request: httpx.Response(200, json={"hits": {"hits": []}})
        )

        query = {"query": {"match_all": {}}}
        result = client.search("line-reaper-messages", query)

        assert len(captured) == 1
        request = captured[0]
        assert request.method == "POST"
        assert request.url.path == "/line-reaper-messages/_search"
        assert httpx.Request("POST", "http://x", json=query).read() == request.read()
        assert result == {"hits": {"hits": []}}

    def test_raises_on_http_error_status(self):
        client = OpenSearchClient(base_url="http://opensearch:9200")
        _install_mock_transport(
            client, lambda request: httpx.Response(500, json={"error": "boom"})
        )

        with pytest.raises(httpx.HTTPStatusError):
            client.search("line-reaper-messages", {"query": {"match_all": {}}})


class TestUpdateDoc:
    def test_posts_partial_doc_to_update_endpoint(self):
        client = OpenSearchClient(base_url="http://opensearch:9200")
        captured = _install_mock_transport(
            client, lambda request: httpx.Response(200, json={"result": "updated"})
        )

        client.update_doc("line-reaper-messages-2026-q3", "M1", {"classified_at": 5000})

        assert len(captured) == 1
        request = captured[0]
        assert request.method == "POST"
        assert request.url.path == "/line-reaper-messages-2026-q3/_update/M1"
        expected_body = httpx.Request(
            "POST", "http://x", json={"doc": {"classified_at": 5000}}
        ).read()
        assert request.read() == expected_body

    def test_raises_on_http_error_status(self):
        client = OpenSearchClient(base_url="http://opensearch:9200")
        _install_mock_transport(
            client, lambda request: httpx.Response(404, json={"error": "not found"})
        )

        with pytest.raises(httpx.HTTPStatusError):
            client.update_doc("line-reaper-messages-2026-q3", "M1", {"classified_at": 5000})


class TestIndexDoc:
    def test_puts_body_to_doc_endpoint(self):
        client = OpenSearchClient(base_url="http://opensearch:9200")
        captured = _install_mock_transport(
            client, lambda request: httpx.Response(200, json={"result": "created"})
        )

        body = {"room_id": "G1", "summary_text": "recap"}
        client.index_doc("line-reaper-summaries", "G1:1000:2000", body)

        assert len(captured) == 1
        request = captured[0]
        assert request.method == "PUT"
        assert request.url.path == "/line-reaper-summaries/_doc/G1:1000:2000"
        assert httpx.Request("PUT", "http://x", json=body).read() == request.read()

    def test_raises_on_http_error_status(self):
        client = OpenSearchClient(base_url="http://opensearch:9200")
        _install_mock_transport(
            client, lambda request: httpx.Response(500, json={"error": "boom"})
        )

        with pytest.raises(httpx.HTTPStatusError):
            client.index_doc("line-reaper-summaries", "G1:1000:2000", {"room_id": "G1"})


class TestAuth:
    def test_basic_auth_header_present_when_credentials_given(self):
        client = OpenSearchClient(
            base_url="http://opensearch:9200", username="admin", password="secret"
        )
        captured = _install_mock_transport(
            client, lambda request: httpx.Response(200, json={"hits": {"hits": []}})
        )

        client.search("line-reaper-messages", {"query": {"match_all": {}}})

        assert "authorization" in captured[0].headers
        assert captured[0].headers["authorization"].startswith("Basic ")

    def test_no_auth_header_when_no_credentials_given(self):
        client = OpenSearchClient(base_url="http://opensearch:9200")
        captured = _install_mock_transport(
            client, lambda request: httpx.Response(200, json={"hits": {"hits": []}})
        )

        client.search("line-reaper-messages", {"query": {"match_all": {}}})

        assert "authorization" not in captured[0].headers


class TestClose:
    def test_close_closes_underlying_client(self):
        client = OpenSearchClient(base_url="http://opensearch:9200")

        client.close()

        assert client._client.is_closed
