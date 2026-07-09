"""E2E tests for jobs.run_daily_summary's manager-notification wiring.

Added per QA review (CRITICAL): run_daily_summary previously had *no* code
path at all that pushed the generated summaries to the manager -- summaries
were written to the `summaries` table and printed to stdout, but the
manager (the original "daily digest -> push to manager" requirement) never
actually received anything.
"""

import json
from datetime import datetime, timezone
from unittest.mock import patch

from app.db.engine import get_connection
from app.repositories import manager, messages, rooms
from jobs import run_daily_summary


def _seed_room_with_message(db_path) -> None:
    ts = int(datetime(2026, 7, 8, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
    conn = get_connection(str(db_path))
    rooms.upsert_room(conn, room_id="G1", name="Team A", room_type="group", added_at=1000)
    messages.insert_message(
        conn, room_id="G1", user_id="U1", user_name="Alice",
        ts=ts, type_="text", text="today's update", raw_json="{}",
    )
    conn.close()


class TestDailySummaryNotifiesManager:
    def test_pushes_summary_to_registered_manager(self, tmp_path, capsys):
        db_path = tmp_path / "test.db"
        _seed_room_with_message(db_path)

        conn = get_connection(str(db_path))
        manager.upsert_manager_profile(conn, line_user_id="U999", display_name="Boss", registered_at=1000)
        conn.close()

        with patch("jobs.run_daily_summary.default_llm_call", return_value=lambda prompt: "fake summary"), \
                patch("app.line.client.LineClient.push_text") as mock_push_text:
            exit_code = run_daily_summary.main(["--date", "2026-07-08", "--db-path", str(db_path)])

        assert exit_code == 0
        mock_push_text.assert_called_once()
        args, _kwargs = mock_push_text.call_args
        assert args[0] == "U999"

        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["pushed"] is True
        assert payload["push_error"] is None

    def test_no_manager_does_not_crash_and_reports_push_failure(self, tmp_path, capsys):
        db_path = tmp_path / "test.db"
        _seed_room_with_message(db_path)

        with patch("jobs.run_daily_summary.default_llm_call", return_value=lambda prompt: "fake summary"), \
                patch("app.line.client.LineClient.push_text") as mock_push_text:
            exit_code = run_daily_summary.main(["--date", "2026-07-08", "--db-path", str(db_path)])

        assert exit_code == 0
        mock_push_text.assert_not_called()

        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["pushed"] is False
        assert payload["push_error"] is not None

        # The summary itself must still be generated/persisted even though
        # the push failed -- a missing manager should not lose the summary.
        conn = get_connection(str(db_path))
        count = conn.execute("SELECT COUNT(*) FROM summaries").fetchone()[0]
        conn.close()
        assert count == 1

    def test_dry_run_never_pushes_even_with_manager_registered(self, tmp_path, capsys):
        db_path = tmp_path / "test.db"
        _seed_room_with_message(db_path)

        conn = get_connection(str(db_path))
        manager.upsert_manager_profile(conn, line_user_id="U999", display_name="Boss", registered_at=1000)
        conn.close()

        with patch("app.line.client.LineClient.push_text") as mock_push_text:
            exit_code = run_daily_summary.main(
                ["--date", "2026-07-08", "--dry-run", "--db-path", str(db_path)]
            )

        assert exit_code == 0
        mock_push_text.assert_not_called()

        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["pushed"] is False
