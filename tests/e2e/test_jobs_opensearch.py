"""E2E tests for jobs.run_alert_scan_opensearch.

Calls main() in-process (no subprocess), following the conventions in
tests/e2e/test_jobs.py. The scan/classification/push work itself is already
covered by tests/unit/test_opensearch_alerting.py and
tests/unit/test_manager_lookup.py -- these tests only verify main() wires
OpenSearchClient/BatchClassifier/manager_lookup/notifier/scan_and_alert
together correctly and never touches the real LLM backend or LINE push
during --dry-run.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from app.config import get_settings
from app.services.classifier import BatchClassifier
from app.services.notifier import NoManagerNotifier, Notifier, NullNotifier
from jobs import run_alert_scan_opensearch


class TestRunAlertScanOpensearchCLI:
    def test_dry_run_never_calls_llm_backend_or_manager_lookup_or_notify(self, capsys):
        with patch(
            "jobs.run_alert_scan_opensearch.llm_backend.build_llm_call"
        ) as mock_build_llm_call, patch(
            "jobs.run_alert_scan_opensearch.manager_lookup.resolve_manager_user_id"
        ) as mock_resolve_manager, patch(
            "jobs.run_alert_scan_opensearch.opensearch_alerting.scan_and_alert",
            return_value=["1", "2"],
        ) as mock_scan_and_alert:
            exit_code = run_alert_scan_opensearch.main(["--dry-run"])

        assert exit_code == 0
        mock_build_llm_call.assert_not_called()
        mock_resolve_manager.assert_not_called()

        mock_scan_and_alert.assert_called_once()
        _, kwargs = mock_scan_and_alert.call_args
        assert kwargs["dry_run"] is True
        notifier_arg = mock_scan_and_alert.call_args[0][2]
        assert isinstance(notifier_arg, NullNotifier)

        out_lines = [line for line in capsys.readouterr().out.strip().splitlines() if line]
        assert len(out_lines) == 1
        payload = json.loads(out_lines[0])
        assert payload["dry_run"] is True
        assert payload["notified_action_item_ids"] == []
        assert payload["preview_candidate_message_ids"] == ["1", "2"]

    def test_normal_run_wires_manager_id_classifier_notifier_and_scan(self, capsys, monkeypatch):
        monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake-token")
        get_settings.cache_clear()

        fake_llm_call = lambda prompt: "[]"  # noqa: E731

        with patch(
            "jobs.run_alert_scan_opensearch.llm_backend.build_llm_call",
            return_value=fake_llm_call,
        ) as mock_build_llm_call, patch(
            "jobs.run_alert_scan_opensearch.manager_lookup.resolve_manager_user_id",
            return_value="U1",
        ) as mock_resolve_manager, patch(
            "jobs.run_alert_scan_opensearch.opensearch_alerting.scan_and_alert",
            return_value=["100", "101"],
        ) as mock_scan_and_alert:
            exit_code = run_alert_scan_opensearch.main([])

        get_settings.cache_clear()

        assert exit_code == 0
        mock_build_llm_call.assert_called_once()
        mock_resolve_manager.assert_called_once()

        mock_scan_and_alert.assert_called_once()
        args, kwargs = mock_scan_and_alert.call_args
        classifier_arg, notifier_arg = args[1], args[2]
        assert isinstance(classifier_arg, BatchClassifier)
        assert isinstance(notifier_arg, Notifier)
        assert notifier_arg._manager_user_id == "U1"
        assert kwargs["dry_run"] is False

        out_lines = [line for line in capsys.readouterr().out.strip().splitlines() if line]
        payload = json.loads(out_lines[0])
        assert payload["dry_run"] is False
        assert payload["notified_action_item_ids"] == ["100", "101"]
        assert payload["preview_candidate_message_ids"] == []

    def test_normal_run_uses_no_manager_notifier_when_manager_unresolved(self, monkeypatch, capsys):
        monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake-token")
        get_settings.cache_clear()

        fake_llm_call = lambda prompt: "[]"  # noqa: E731

        with patch(
            "jobs.run_alert_scan_opensearch.llm_backend.build_llm_call",
            return_value=fake_llm_call,
        ), patch(
            "jobs.run_alert_scan_opensearch.manager_lookup.resolve_manager_user_id",
            return_value=None,
        ), patch(
            "jobs.run_alert_scan_opensearch.opensearch_alerting.scan_and_alert",
            return_value=[],
        ) as mock_scan_and_alert:
            exit_code = run_alert_scan_opensearch.main([])

        get_settings.cache_clear()

        assert exit_code == 0
        notifier_arg = mock_scan_and_alert.call_args[0][2]
        assert isinstance(notifier_arg, NoManagerNotifier)


class TestNullLlmCall:
    """_null_llm_call must extract expected message_ids from whichever
    prompt format scan_and_alert actually built -- the bracket-tag format
    used in ANALYSIS_MODE=llm, or the JSON-embedded format used in
    ANALYSIS_MODE=claude_cli (see app.services.opensearch_alerting's two
    prompt builders) -- so --dry-run works correctly under either mode."""

    def test_extracts_ids_from_bracket_tag_format(self):
        prompt = "some instructions\n\n[message_id=1] hello\n[message_id=2] world"

        result = json.loads(run_alert_scan_opensearch._null_llm_call(prompt))

        assert {entry["message_id"] for entry in result} == {1, 2}
        assert all(entry["is_action_item"] is False for entry in result)

    def test_extracts_ids_from_json_embedded_format(self):
        prompt = (
            "some skill criteria text\n\n## Input\n\n"
            '{"manager_role": "", "messages": [{"message_id": 1, "text": "hello"}, '
            '{"message_id": 2, "text": "world"}]}'
        )

        result = json.loads(run_alert_scan_opensearch._null_llm_call(prompt))

        assert {entry["message_id"] for entry in result} == {1, 2}

    def test_no_ids_found_returns_empty_list(self):
        result = json.loads(run_alert_scan_opensearch._null_llm_call("no ids here"))

        assert result == []
