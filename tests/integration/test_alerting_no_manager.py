"""Integration test for the CRITICAL "no manager registered" scenario.

Per QA review: previously, scanning with no manager registered used a
NullNotifier that silently succeeded, causing action items to be marked
"notified" without any real push ever happening -- an alert nobody would
ever see, permanently un-retryable (no notified -> open transition
exists). This must instead leave the action item "open" (so it is retried
once a manager registers) and log the failure loudly.
"""

import logging
import time

from unittest.mock import MagicMock

import pytest

from app.db.engine import get_connection, init_schema
from app.models.domain import ClassifierResult
from app.repositories import messages, rooms
from app.services import alerting
from app.services.notifier import build_notifier


class _FakeSettings:
    line_channel_access_token = "token"


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "test.db"
    connection = get_connection(str(db_path))
    init_schema(connection)
    rooms.upsert_room(connection, room_id="G1", name="Team A", room_type="group", added_at=1000)
    yield connection
    connection.close()


class TestScanAndAlertWithoutManager:
    def test_action_item_stays_open_and_logs_error_when_no_manager_registered(self, conn, caplog):
        now_ms = int(time.time() * 1000)
        message_id = messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice",
            ts=now_ms, type_="text", text="這個要怎麼處理?", raw_json="{}",
        )

        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            message_id: ClassifierResult(is_action_item=True, description="please follow up", confidence=0.9)
        }

        with caplog.at_level(logging.ERROR):
            notifier = build_notifier(conn, _FakeSettings(), dry_run=False)
            notified_ids = alerting.scan_and_alert(
                conn, window_min=60, classifier=mock_classifier, notifier=notifier
            )

        # Nothing was actually notified -- the action item must NOT be
        # silently marked "notified" just because .notify() didn't raise.
        assert notified_ids == []

        row = conn.execute("SELECT * FROM action_items").fetchone()
        assert row is not None
        assert row["status"] == "open"
        assert row["notified_at"] is None

        assert any("manager" in record.message.lower() for record in caplog.records)

    def test_retry_succeeds_once_a_manager_registers(self, conn):
        """The item created while there was no manager must be retried and
        successfully notified on a later scan once a manager exists.
        """
        now_ms = int(time.time() * 1000)
        message_id = messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice",
            ts=now_ms, type_="text", text="這個要怎麼處理?", raw_json="{}",
        )

        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            message_id: ClassifierResult(is_action_item=True, description="please follow up", confidence=0.9)
        }

        no_manager_notifier = build_notifier(conn, _FakeSettings(), dry_run=False)
        first_pass_ids = alerting.scan_and_alert(
            conn, window_min=60, classifier=mock_classifier, notifier=no_manager_notifier
        )
        assert first_pass_ids == []

        from app.repositories import manager

        manager.upsert_manager_profile(conn, line_user_id="U999", display_name="Boss", registered_at=now_ms)

        working_notifier = MagicMock()
        second_pass_ids = alerting.scan_and_alert(
            conn, window_min=60, classifier=mock_classifier, notifier=working_notifier
        )

        assert len(second_pass_ids) == 1
        working_notifier.notify.assert_called_once()

        row = conn.execute("SELECT * FROM action_items").fetchone()
        assert row["status"] == "notified"
