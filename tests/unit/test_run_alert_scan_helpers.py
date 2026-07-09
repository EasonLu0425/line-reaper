"""Unit tests for jobs.run_alert_scan's `_open_connection` helper.

`build_notifier` itself (dry-run / no-manager / manager-registered
branches) moved to the shared `app.services.notifier` module and is now
covered directly in tests/unit/test_notifier_factory.py -- this file only
covers the job's own connection-opening wiring.
"""

from jobs.run_alert_scan import _open_connection


class TestOpenConnection:
    def test_opens_the_real_db_path_regardless_of_dry_run_flag(self, tmp_path):
        """Per QA review: --dry-run must NOT switch to an isolated in-memory
        DB -- it must still read/write the real `db_path` so it can serve as
        a genuine pre-flight preview against real data. Only the LLM call
        and the LINE push are no-op'd elsewhere (see jobs.run_alert_scan.main).
        """
        db_path = tmp_path / "test.db"

        conn = _open_connection(str(db_path))

        assert db_path.exists()
        conn.close()

    def test_falls_back_to_configured_default_when_no_path_given(self, tmp_path, monkeypatch):
        default_path = tmp_path / "default.db"
        monkeypatch.setenv("DB_PATH", str(default_path))
        from app.config import get_settings

        get_settings.cache_clear()
        try:
            conn = _open_connection(None)
            assert default_path.exists()
            conn.close()
        finally:
            get_settings.cache_clear()
