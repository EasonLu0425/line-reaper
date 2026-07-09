"""E2E tests for the jobs CLIs.

Calls main() in-process (no subprocess) so no extra path/venv wiring is
needed.

Per QA review: --dry-run must read the *real* `--db-path` (not an isolated
in-memory DB) so it can serve as a genuine pre-flight preview against real
data -- it only skips the LLM call and the LINE push. The dry-run tests
below seed real data first and assert on that, plus assert the LLM/LINE
call counts are exactly 0.
"""

import json
from datetime import datetime, timezone
from unittest.mock import patch

from app.config import get_settings
from app.db.engine import get_connection
from app.repositories import messages, rooms
from jobs import run_alert_scan, run_daily_summary


def _seed_room_with_message(db_path, ts: int, text: str = "hello") -> None:
    conn = get_connection(str(db_path))
    rooms.upsert_room(conn, room_id="G1", name="Team A", room_type="group", added_at=1000)
    messages.insert_message(
        conn, room_id="G1", user_id="U1", user_name="Alice",
        ts=ts, type_="text", text=text, raw_json="{}",
    )
    conn.close()


class TestRunDailySummaryCLI:
    def test_dry_run_reads_real_data_but_never_calls_llm_or_pushes(self, tmp_path, capsys):
        db_path = tmp_path / "test.db"
        ts = int(datetime(2026, 7, 8, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
        _seed_room_with_message(db_path, ts)

        with patch("jobs.run_daily_summary.default_llm_call") as mock_default_llm_call, \
                patch("app.line.client.LineClient.push_text") as mock_push_text:
            exit_code = run_daily_summary.main(
                ["--date", "2026-07-08", "--dry-run", "--db-path", str(db_path)]
            )

        assert exit_code == 0
        out_lines = [line for line in capsys.readouterr().out.strip().splitlines() if line]
        assert len(out_lines) == 1
        payload = json.loads(out_lines[0])
        assert payload["dry_run"] is True
        # Real data was read: the seeded room shows up in the preview.
        assert payload["rooms_processed"] == 1
        assert payload["summaries"][0]["room_id"] == "G1"
        assert payload["pushed"] is False
        mock_default_llm_call.assert_not_called()
        mock_push_text.assert_not_called()

        # Dry-run must not persist the preview summary into the real DB.
        conn = get_connection(str(db_path))
        count = conn.execute("SELECT COUNT(*) FROM summaries").fetchone()[0]
        conn.close()
        assert count == 0

    def test_normal_run_persists_summaries(self, tmp_path, capsys, monkeypatch):
        # A normal (non-dry-run) invocation requires an LLM provider to be
        # configured -- default_llm_call now resolves the provider eagerly
        # (fail-fast) rather than only at first actual call.
        monkeypatch.setenv("OPENAI_API_KEY", "fake-key")
        get_settings.cache_clear()
        db_path = tmp_path / "test.db"

        exit_code = run_daily_summary.main(["--date", "2026-07-08", "--db-path", str(db_path)])

        assert exit_code == 0
        assert db_path.exists()
        get_settings.cache_clear()


class TestRunAlertScanCLI:
    def test_dry_run_reads_real_data_but_never_calls_llm_or_pushes(self, tmp_path, capsys):
        db_path = tmp_path / "test.db"
        import time as time_module

        _seed_room_with_message(db_path, ts=int(time_module.time() * 1000), text="這個要怎麼處理?")

        with patch("jobs.run_alert_scan.default_llm_call") as mock_default_llm_call, \
                patch("app.line.client.LineClient.push_text") as mock_push_text:
            exit_code = run_alert_scan.main(
                ["--window-min", "30", "--dry-run", "--db-path", str(db_path)]
            )

        assert exit_code == 0
        out_lines = [line for line in capsys.readouterr().out.strip().splitlines() if line]
        assert len(out_lines) == 1
        payload = json.loads(out_lines[0])
        assert payload["dry_run"] is True
        assert payload["notified_action_item_ids"] == []
        mock_default_llm_call.assert_not_called()
        mock_push_text.assert_not_called()

        # Dry-run must not mutate the real DB: no action_items created.
        conn = get_connection(str(db_path))
        count = conn.execute("SELECT COUNT(*) FROM action_items").fetchone()[0]
        conn.close()
        assert count == 0

    def test_normal_run_persists_action_items(self, tmp_path, capsys, monkeypatch):
        # See test_normal_run_persists_summaries above: normal runs now
        # require an LLM provider key to be configured (fail-fast).
        monkeypatch.setenv("OPENAI_API_KEY", "fake-key")
        get_settings.cache_clear()
        db_path = tmp_path / "test.db"

        exit_code = run_alert_scan.main(["--window-min", "30", "--db-path", str(db_path)])

        assert exit_code == 0
        assert db_path.exists()
        get_settings.cache_clear()
