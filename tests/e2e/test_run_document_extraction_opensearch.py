"""E2E tests for jobs.run_document_extraction_opensearch.

Calls main() in-process (no subprocess), following the conventions in
tests/e2e/test_run_alert_scan_opensearch... (see
jobs.run_alert_scan_opensearch's own e2e test). The extraction work itself
is already covered by tests/unit/test_document_extraction.py -- these tests
only verify main() wires OpenSearchClient/llm_backend/extract_document_metadata
together correctly, and that --dry-run never calls the real LLM backend or
OpenSearch update_doc.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from app.services import document_extraction
from jobs import run_document_extraction_opensearch


class TestRunDocumentExtractionOpensearchCLI:
    def test_dry_run_never_calls_real_llm_backend(self, capsys):
        with patch(
            "jobs.run_document_extraction_opensearch.llm_backend.build_llm_call"
        ) as mock_build_llm_call, patch(
            "jobs.run_document_extraction_opensearch.document_extraction.extract_document_metadata",
            return_value=["1", "2"],
        ) as mock_extract:
            exit_code = run_document_extraction_opensearch.main(["--dry-run"])

        assert exit_code == 0
        mock_build_llm_call.assert_not_called()

        mock_extract.assert_called_once()
        args, kwargs = mock_extract.call_args
        assert kwargs["dry_run"] is True

        out_lines = [line for line in capsys.readouterr().out.strip().splitlines() if line]
        assert len(out_lines) == 1
        payload = json.loads(out_lines[0])
        assert payload["dry_run"] is True
        assert payload["processed_line_message_ids"] == ["1", "2"]

    def test_normal_run_wires_client_llm_call_and_extract(self, capsys):
        fake_llm_call = lambda prompt: "{}"  # noqa: E731

        with patch(
            "jobs.run_document_extraction_opensearch.llm_backend.build_llm_call",
            return_value=fake_llm_call,
        ) as mock_build_llm_call, patch(
            "jobs.run_document_extraction_opensearch.document_extraction.extract_document_metadata",
            return_value=["100"],
        ) as mock_extract:
            exit_code = run_document_extraction_opensearch.main([])

        assert exit_code == 0
        mock_build_llm_call.assert_called_once()

        mock_extract.assert_called_once()
        args, kwargs = mock_extract.call_args
        assert args[1] is fake_llm_call
        assert kwargs["dry_run"] is False

        out_lines = [line for line in capsys.readouterr().out.strip().splitlines() if line]
        payload = json.loads(out_lines[0])
        assert payload["dry_run"] is False
        assert payload["processed_line_message_ids"] == ["100"]

    def test_max_files_and_context_window_args_passed_through(self):
        with patch("jobs.run_document_extraction_opensearch.llm_backend.build_llm_call"), patch(
            "jobs.run_document_extraction_opensearch.document_extraction.extract_document_metadata",
            return_value=[],
        ) as mock_extract:
            run_document_extraction_opensearch.main(
                ["--max-files", "10", "--context-window-ms", "1000", "--dry-run"]
            )

        _, kwargs = mock_extract.call_args
        assert kwargs["max_files"] == 10
        assert kwargs["context_window_ms"] == 1000

    def test_defaults_match_service_module_constants(self):
        with patch("jobs.run_document_extraction_opensearch.llm_backend.build_llm_call"), patch(
            "jobs.run_document_extraction_opensearch.document_extraction.extract_document_metadata",
            return_value=[],
        ) as mock_extract:
            run_document_extraction_opensearch.main(["--dry-run"])

        _, kwargs = mock_extract.call_args
        assert kwargs["max_files"] == document_extraction.DEFAULT_MAX_FILES_PER_RUN
        assert kwargs["context_window_ms"] == document_extraction.DEFAULT_CONTEXT_WINDOW_MS

    def test_dry_run_closes_client_even_on_success(self):
        with patch(
            "jobs.run_document_extraction_opensearch.OpenSearchClient"
        ) as mock_client_cls, patch(
            "jobs.run_document_extraction_opensearch.llm_backend.build_llm_call"
        ), patch(
            "jobs.run_document_extraction_opensearch.document_extraction.extract_document_metadata",
            return_value=[],
        ):
            run_document_extraction_opensearch.main(["--dry-run"])

        mock_client_cls.return_value.close.assert_called_once()
