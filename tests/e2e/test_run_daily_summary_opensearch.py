"""E2E tests for jobs.run_daily_summary_opensearch.

Calls main() in-process (no subprocess), following the conventions in
tests/e2e/test_jobs_opensearch.py. The summarization work itself is already
covered by tests/unit/test_opensearch_summarizer.py -- these tests only
verify main() wires OpenSearchClient/manager_lookup/opensearch_rooms/
opensearch_summarizer/notifier together correctly, and that --dry-run never
persists or pushes.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from app.config import get_settings
from app.services.notifier import NoManagerNotifier, Notifier, NullNotifier
from jobs import run_daily_summary_opensearch


class TestRunDailySummaryOpensearchCLI:
    def test_dry_run_never_persists_or_pushes(self, capsys):
        with patch(
            "jobs.run_daily_summary_opensearch.OpenSearchClient"
        ) as mock_client_cls, patch(
            "jobs.run_daily_summary_opensearch.llm_backend.build_llm_call"
        ) as mock_build_llm_call, patch(
            "jobs.run_daily_summary_opensearch.manager_lookup.resolve_manager_user_id"
        ) as mock_resolve_manager, patch(
            "jobs.run_daily_summary_opensearch.opensearch_rooms.list_active_room_ids",
            return_value=["G1", "G2"],
        ) as mock_list_rooms, patch(
            "jobs.run_daily_summary_opensearch.opensearch_rooms.get_room_name",
            return_value="Team A",
        ), patch(
            "jobs.run_daily_summary_opensearch.opensearch_summarizer.summarize_room",
            return_value="a dry-run preview summary",
        ) as mock_summarize_room, patch(
            "app.line.client.LineClient.push_text"
        ) as mock_push_text:
            exit_code = run_daily_summary_opensearch.main(["--date", "2026-07-08", "--dry-run"])

        assert exit_code == 0
        mock_build_llm_call.assert_not_called()
        mock_resolve_manager.assert_not_called()
        mock_push_text.assert_not_called()

        mock_list_rooms.assert_called_once()
        assert mock_summarize_room.call_count == 2
        for call in mock_summarize_room.call_args_list:
            assert call.kwargs["persist"] is False

        mock_client_cls.return_value.close.assert_called_once()

        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["dry_run"] is True
        assert payload["pushed"] is False
        assert payload["push_error"] is None
        assert len(payload["summaries"]) == 2

    def test_explicit_rooms_skip_room_discovery(self, capsys):
        with patch("jobs.run_daily_summary_opensearch.OpenSearchClient"), patch(
            "jobs.run_daily_summary_opensearch.llm_backend.build_llm_call"
        ), patch(
            "jobs.run_daily_summary_opensearch.manager_lookup.resolve_manager_user_id",
            return_value="U1",
        ), patch(
            "jobs.run_daily_summary_opensearch.opensearch_rooms.list_active_room_ids"
        ) as mock_list_rooms, patch(
            "jobs.run_daily_summary_opensearch.opensearch_rooms.get_room_name",
            return_value="Team A",
        ), patch(
            "jobs.run_daily_summary_opensearch.opensearch_summarizer.summarize_room",
            return_value="recap",
        ), patch(
            "app.line.client.LineClient.push_text"
        ):
            exit_code = run_daily_summary_opensearch.main(
                ["--date", "2026-07-08", "--rooms", "G9"]
            )

        assert exit_code == 0
        mock_list_rooms.assert_not_called()

    def test_normal_run_wires_manager_resolution_summarizer_and_notifier(self, capsys, monkeypatch):
        monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake-token")
        get_settings.cache_clear()

        fake_llm_call = lambda prompt: "recap"  # noqa: E731

        with patch("jobs.run_daily_summary_opensearch.OpenSearchClient"), patch(
            "jobs.run_daily_summary_opensearch.llm_backend.build_llm_call",
            return_value=fake_llm_call,
        ) as mock_build_llm_call, patch(
            "jobs.run_daily_summary_opensearch.manager_lookup.resolve_manager_user_id",
            return_value="U1",
        ) as mock_resolve_manager, patch(
            "jobs.run_daily_summary_opensearch.opensearch_rooms.list_active_room_ids",
            return_value=["G1"],
        ), patch(
            "jobs.run_daily_summary_opensearch.opensearch_rooms.get_room_name",
            return_value="Team A",
        ), patch(
            "jobs.run_daily_summary_opensearch.opensearch_summarizer.summarize_room",
            return_value="a real summary",
        ) as mock_summarize_room, patch(
            "app.line.client.LineClient.push_text"
        ) as mock_push_text:
            exit_code = run_daily_summary_opensearch.main(["--date", "2026-07-08"])

        get_settings.cache_clear()

        assert exit_code == 0
        mock_build_llm_call.assert_called_once()
        mock_resolve_manager.assert_called_once()

        assert mock_summarize_room.call_count == 1
        assert mock_summarize_room.call_args.kwargs["persist"] is True

        mock_push_text.assert_called_once()
        args, _kwargs = mock_push_text.call_args
        assert args[0] == "U1"

        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["pushed"] is True
        assert payload["push_error"] is None

    def test_push_failure_is_caught_and_reported(self, capsys, monkeypatch):
        monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake-token")
        get_settings.cache_clear()

        fake_llm_call = lambda prompt: "recap"  # noqa: E731

        with patch("jobs.run_daily_summary_opensearch.OpenSearchClient"), patch(
            "jobs.run_daily_summary_opensearch.llm_backend.build_llm_call",
            return_value=fake_llm_call,
        ), patch(
            "jobs.run_daily_summary_opensearch.manager_lookup.resolve_manager_user_id",
            return_value="U1",
        ), patch(
            "jobs.run_daily_summary_opensearch.opensearch_rooms.list_active_room_ids",
            return_value=["G1"],
        ), patch(
            "jobs.run_daily_summary_opensearch.opensearch_rooms.get_room_name",
            return_value="Team A",
        ), patch(
            "jobs.run_daily_summary_opensearch.opensearch_summarizer.summarize_room",
            return_value="a real summary",
        ), patch(
            "app.line.client.LineClient.push_text", side_effect=RuntimeError("push exploded")
        ):
            exit_code = run_daily_summary_opensearch.main(["--date", "2026-07-08"])

        get_settings.cache_clear()

        assert exit_code == 0
        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["pushed"] is False
        assert payload["push_error"] == "push exploded"
        # The already-computed summary must still be reported even though
        # the push failed.
        assert len(payload["summaries"]) == 1

    def test_no_manager_resolved_does_not_crash_and_reports_push_failure(self, capsys, monkeypatch):
        monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake-token")
        get_settings.cache_clear()

        fake_llm_call = lambda prompt: "recap"  # noqa: E731

        with patch("jobs.run_daily_summary_opensearch.OpenSearchClient"), patch(
            "jobs.run_daily_summary_opensearch.llm_backend.build_llm_call",
            return_value=fake_llm_call,
        ), patch(
            "jobs.run_daily_summary_opensearch.manager_lookup.resolve_manager_user_id",
            return_value=None,
        ), patch(
            "jobs.run_daily_summary_opensearch.opensearch_rooms.list_active_room_ids",
            return_value=["G1"],
        ), patch(
            "jobs.run_daily_summary_opensearch.opensearch_rooms.get_room_name",
            return_value="Team A",
        ), patch(
            "jobs.run_daily_summary_opensearch.opensearch_summarizer.summarize_room",
            return_value="a real summary",
        ), patch(
            "app.line.client.LineClient.push_text"
        ) as mock_push_text:
            exit_code = run_daily_summary_opensearch.main(["--date", "2026-07-08"])

        get_settings.cache_clear()

        assert exit_code == 0
        mock_push_text.assert_not_called()
        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["pushed"] is False
        assert payload["push_error"] is not None
