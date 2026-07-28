"""Thin facade over OpenSearch's plain REST API.

Deliberately implemented on top of `httpx` (already a project dependency)
rather than `opensearch-py`/`boto3` -- this phase only needs `_search` and
`_update`, which are trivial to hit directly over HTTP, so pulling in a
dedicated client SDK isn't justified yet.
"""

from __future__ import annotations

from typing import Any

import httpx


class OpenSearchClient:
    def __init__(self, base_url: str, username: str = "", password: str = "") -> None:
        auth = (username, password) if username or password else None
        self._client = httpx.Client(base_url=base_url, auth=auth, timeout=10.0)

    def search(self, index: str, query: dict[str, Any]) -> dict[str, Any]:
        response = self._client.post(f"/{index}/_search", json=query)
        response.raise_for_status()
        return response.json()

    def update_doc(self, index: str, doc_id: str, partial_doc: dict[str, Any]) -> None:
        response = self._client.post(f"/{index}/_update/{doc_id}", json={"doc": partial_doc})
        response.raise_for_status()

    def index_doc(self, index: str, doc_id: str, body: dict[str, Any]) -> None:
        """Idempotent full-document PUT (create-or-overwrite by `doc_id`),
        as opposed to `update_doc`'s partial-field update. Used by writers
        that own the entire document (e.g.
        app.repositories.opensearch_summaries.create_summary), unlike
        `update_doc`'s partial-merge semantics used by callers that only
        touch one or two fields of an existing doc.
        """
        response = self._client.put(f"/{index}/_doc/{doc_id}", json=body)
        response.raise_for_status()

    def close(self) -> None:
        self._client.close()
