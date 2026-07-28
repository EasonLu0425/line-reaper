"""Unit tests for app.services.document_extraction.

Follows the MagicMock/monkeypatched-repository-function test-double style
established in tests/unit/test_opensearch_alerting.py: rather than a stub
OpenSearchClient, this patches
opensearch_messages.find_unextracted_files / find_text_context directly, and
uses a plain MagicMock for the OpenSearchClient itself (only `update_doc` is
ever called on it by this service).
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from app.services import document_extraction


def _file_msg(line_message_id: str, room_id: str, ts: int = 1000, **extra) -> dict:
    return {
        "line_message_id": line_message_id,
        "room_id": room_id,
        "ts": ts,
        "message_type": "file",
        "file_name": "quote.pdf",
        "_id": line_message_id,
        "_index": "line-reaper-messages-2026-q3",
        **extra,
    }


def _patch_repo(unextracted, context_by_call=None):
    """Patch find_unextracted_files to return `unextracted` and
    find_text_context to return `context_by_call` (a single list reused for
    every call) or [] if not given."""
    return patch.multiple(
        "app.services.document_extraction.opensearch_messages",
        find_unextracted_files=MagicMock(return_value=unextracted),
        find_text_context=MagicMock(return_value=context_by_call or []),
    )


class TestExtractDocumentMetadata:
    def test_file_with_no_nearby_context_still_processed(self):
        client = MagicMock()
        llm_call = MagicMock(
            return_value=json.dumps({"extracted_customer": "A公司", "extracted_doc_type": "報價單"})
        )
        msg = _file_msg("1", "G1")

        with _patch_repo([msg], context_by_call=[]):
            result = document_extraction.extract_document_metadata(client, llm_call)

        assert result == ["1"]
        client.update_doc.assert_called_once_with(
            "line-reaper-messages-2026-q3", "1", {"extracted_customer": "A公司", "extracted_doc_type": "報價單"}
        )

    def test_malformed_llm_response_logged_and_skipped_without_aborting(self):
        client = MagicMock()
        msg1 = _file_msg("1", "G1")
        msg2 = _file_msg("2", "G1")

        # First call (msg1) returns malformed JSON; second call (msg2) is
        # valid -- tracked by call count rather than prompt sniffing, since
        # both messages produce structurally similar prompts.
        calls = {"n": 0}

        def llm_call(prompt):
            calls["n"] += 1
            if calls["n"] == 1:
                return "not valid json"
            return json.dumps({"extracted_customer": None, "extracted_doc_type": "合約"})

        with _patch_repo([msg1, msg2]):
            result = document_extraction.extract_document_metadata(client, llm_call)

        assert result == ["1", "2"]
        client.update_doc.assert_called_once_with(
            "line-reaper-messages-2026-q3", "2", {"extracted_customer": None, "extracted_doc_type": "合約"}
        )

    def test_dry_run_never_calls_update_doc_but_still_calls_llm(self):
        client = MagicMock()
        llm_call = MagicMock(
            return_value=json.dumps({"extracted_customer": "A公司", "extracted_doc_type": "報價單"})
        )
        msg = _file_msg("1", "G1")

        with _patch_repo([msg]):
            result = document_extraction.extract_document_metadata(client, llm_call, dry_run=True)

        llm_call.assert_called_once()
        client.update_doc.assert_not_called()
        assert result == ["1"]

    def test_both_fields_none_still_written_back(self):
        client = MagicMock()
        llm_call = MagicMock(
            return_value=json.dumps({"extracted_customer": None, "extracted_doc_type": None})
        )
        msg = _file_msg("1", "G1")

        with _patch_repo([msg]):
            document_extraction.extract_document_metadata(client, llm_call)

        client.update_doc.assert_called_once_with(
            "line-reaper-messages-2026-q3", "1", {"extracted_customer": None, "extracted_doc_type": None}
        )

    def test_write_back_targets_docs_own_index_not_alias(self):
        client = MagicMock()
        llm_call = MagicMock(
            return_value=json.dumps({"extracted_customer": "A公司", "extracted_doc_type": "報價單"})
        )
        msg = _file_msg("1", "G1", _index="line-reaper-messages-2025-q4")

        with _patch_repo([msg]):
            document_extraction.extract_document_metadata(client, llm_call)

        used_index = client.update_doc.call_args[0][0]
        assert used_index == "line-reaper-messages-2025-q4"
        assert used_index != "line-reaper-messages"

    def test_max_files_and_context_window_passed_through_to_repository(self):
        client = MagicMock()
        llm_call = MagicMock(
            return_value=json.dumps({"extracted_customer": None, "extracted_doc_type": None})
        )
        msg = _file_msg("1", "G1", ts=5000)

        with patch(
            "app.services.document_extraction.opensearch_messages.find_unextracted_files",
            return_value=[msg],
        ) as mock_find_unextracted, patch(
            "app.services.document_extraction.opensearch_messages.find_text_context",
            return_value=[],
        ) as mock_find_context:
            document_extraction.extract_document_metadata(
                client, llm_call, max_files=42, context_window_ms=999
            )

        mock_find_unextracted.assert_called_once_with(client, size=42)
        mock_find_context.assert_called_once_with(
            client, room_id="G1", around_ts=5000, window_ms=999
        )

    def test_no_unextracted_files_returns_empty_list(self):
        client = MagicMock()
        llm_call = MagicMock()

        with _patch_repo([]):
            result = document_extraction.extract_document_metadata(client, llm_call)

        assert result == []
        llm_call.assert_not_called()
        client.update_doc.assert_not_called()


class TestBuildExtractionPrompt:
    def test_uses_file_name_when_present(self):
        msg = _file_msg("1", "G1", file_name="quote.pdf")

        prompt = document_extraction._build_extraction_prompt(msg, [])

        assert "quote.pdf" in prompt

    def test_falls_back_to_file_uri_when_file_name_empty(self):
        msg = _file_msg("1", "G1", file_name="", file_uri="https://example.com/img.jpg")
        del msg["file_name"]
        msg["file_uri"] = "https://example.com/img.jpg"

        prompt = document_extraction._build_extraction_prompt(msg, [])

        assert "https://example.com/img.jpg" in prompt

    def test_includes_context_messages_in_chronological_order(self):
        msg = _file_msg("1", "G1")
        context = [
            {"text": "附上A公司的報價單", "ts": 900},
            {"text": "請盡快確認", "ts": 950},
        ]

        prompt = document_extraction._build_extraction_prompt(msg, context)

        assert prompt.index("附上A公司的報價單") < prompt.index("請盡快確認")

    def test_instructs_traditional_chinese_and_no_fabrication(self):
        msg = _file_msg("1", "G1")

        prompt = document_extraction._build_extraction_prompt(msg, [])

        assert "繁體中文" in prompt
        assert "null" in prompt
