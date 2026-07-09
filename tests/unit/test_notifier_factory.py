"""Unit tests for app.services.notifier.build_notifier and its notifier
implementations (Notifier / NullNotifier / NoManagerNotifier).

Added per QA review (CRITICAL): previously, when no manager was
registered, `_build_notifier` (in jobs.run_alert_scan) returned a
`_NullNotifier` whose `.notify()` silently succeeded -- indistinguishable
from a real successful push. That let `alerting._notify_and_transition`
mark action items "notified" even though nothing was ever pushed. The
fix: `build_notifier` now returns a distinct `NoManagerNotifier` that
*raises* on `.notify()`/`.notify_daily_summary()`, so callers relying on
try/except-based retry logic correctly treat "no manager" as a failure.
"""

import logging

import pytest

from app.db.engine import get_connection, init_schema
from app.line.client import LineClient
from app.repositories import manager
from app.services.notifier import (
    NoManagerNotifier,
    NoManagerRegisteredError,
    Notifier,
    NullNotifier,
    build_notifier,
)


class _FakeSettings:
    line_channel_access_token = "token"


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "test.db"
    connection = get_connection(str(db_path))
    init_schema(connection)
    yield connection
    connection.close()


class TestBuildNotifier:
    def test_dry_run_always_returns_null_notifier(self, conn):
        result = build_notifier(conn, _FakeSettings(), dry_run=True)

        assert isinstance(result, NullNotifier)

    def test_no_manager_registered_returns_no_manager_notifier(self, conn, caplog):
        with caplog.at_level(logging.ERROR):
            result = build_notifier(conn, _FakeSettings(), dry_run=False)

        assert isinstance(result, NoManagerNotifier)
        assert any("no manager" in record.message.lower() for record in caplog.records)

    def test_manager_registered_returns_notifier_bound_to_line_client(self, conn):
        manager.upsert_manager_profile(conn, line_user_id="U999", display_name="Boss", registered_at=1000)

        result = build_notifier(conn, _FakeSettings(), dry_run=False)

        assert isinstance(result, Notifier)
        assert isinstance(result._client, LineClient)
        assert result._manager_user_id == "U999"


class TestNullNotifier:
    def test_notify_is_a_no_op(self):
        notifier = NullNotifier()

        assert notifier.notify({"room_id": "G1", "description": "x"}) is None

    def test_notify_daily_summary_is_a_no_op(self):
        notifier = NullNotifier()

        assert notifier.notify_daily_summary("2026-07-08", []) is None


class TestNoManagerNotifier:
    def test_notify_raises(self):
        notifier = NoManagerNotifier()

        with pytest.raises(NoManagerRegisteredError):
            notifier.notify({"room_id": "G1", "description": "x"})

    def test_notify_daily_summary_raises(self):
        notifier = NoManagerNotifier()

        with pytest.raises(NoManagerRegisteredError):
            notifier.notify_daily_summary("2026-07-08", [])
