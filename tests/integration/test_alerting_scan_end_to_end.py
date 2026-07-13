"""Integration tests for app.services.alerting.scan_and_alert against a real
SQLite DB (rather than a MagicMock connection).

Added to close a coverage gap: tests/unit/test_alerting.py only exercises
scan_and_alert's room-grouping/batching behavior with a MagicMock conn (so
classifier/notifier side effects are never actually persisted). These tests
cover the full happy path: message -> batch-classify positive ->
action_item created -> transitioned to notified -> notifier invoked -- plus
the negative classification and duplicate-message no-op branches.
"""

import time
from unittest.mock import MagicMock

import pytest

from app.db.engine import get_connection, init_schema
from app.models.domain import ClassifierResult
from app.repositories import action_items, messages, rooms
from app.services import alerting


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "test.db"
    connection = get_connection(str(db_path))
    init_schema(connection)
    rooms.upsert_room(connection, room_id="G1", name="Team A", room_type="group", added_at=1000)
    yield connection
    connection.close()


def _insert_message(conn, ts: int, text: str = "這個要怎麼處理") -> int:
    return messages.insert_message(
        conn, room_id="G1", user_id="U1", user_name="Alice",
        ts=ts, type_="text", text=text, raw_json="{}",
    )


class TestScanAndAlertEndToEnd:
    def test_positive_classification_creates_notifies_and_transitions_action_item(self, conn):
        now_ms = int(time.time() * 1000)
        message_id = _insert_message(conn, ts=now_ms)

        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            message_id: ClassifierResult(is_action_item=True, description="please follow up", confidence=0.95)
        }
        mock_notifier = MagicMock()

        notified_ids = alerting.scan_and_alert(
            conn, classifier=mock_classifier, notifier=mock_notifier
        )

        assert len(notified_ids) == 1
        mock_notifier.notify.assert_called_once()

        item = action_items.get(conn, notified_ids[0])
        assert item["status"] == "notified"
        assert item["description"] == "please follow up"

    def test_negative_classification_creates_no_action_item(self, conn):
        now_ms = int(time.time() * 1000)
        message_id = _insert_message(conn, ts=now_ms)

        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            message_id: ClassifierResult(is_action_item=False, description=None, confidence=0.1)
        }
        mock_notifier = MagicMock()

        notified_ids = alerting.scan_and_alert(
            conn, classifier=mock_classifier, notifier=mock_notifier
        )

        assert notified_ids == []
        mock_notifier.notify.assert_not_called()

        count = conn.execute("SELECT COUNT(*) FROM action_items").fetchone()[0]
        assert count == 0

    def test_pre_existing_open_action_item_is_retried_and_notified_without_duplicate_row(self, conn):
        """A message that already has an "open" action item (e.g. created on
        a previous run whose LINE push failed) must be retried -- notified
        and transitioned -- without ever creating a second action_items row
        for the same message (uq_action_items_msg).
        """
        now_ms = int(time.time() * 1000)
        message_id = _insert_message(conn, ts=now_ms)
        existing_id = action_items.create_action_item(
            conn, message_id=message_id, room_id="G1", description="existing", detected_at=now_ms
        )

        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            message_id: ClassifierResult(is_action_item=True, description="duplicate attempt", confidence=0.9)
        }
        mock_notifier = MagicMock()

        notified_ids = alerting.scan_and_alert(
            conn, classifier=mock_classifier, notifier=mock_notifier
        )

        assert notified_ids == [existing_id]
        mock_notifier.notify.assert_called_once()

        count = conn.execute("SELECT COUNT(*) FROM action_items").fetchone()[0]
        assert count == 1

        item = action_items.get(conn, existing_id)
        assert item["status"] == "notified"

    def test_already_notified_action_item_is_not_re_notified(self, conn):
        now_ms = int(time.time() * 1000)
        message_id = _insert_message(conn, ts=now_ms)
        existing_id = action_items.create_action_item(
            conn, message_id=message_id, room_id="G1", description="existing", detected_at=now_ms
        )
        action_items.transition(conn, existing_id, from_status="open", to_status="notified")

        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            message_id: ClassifierResult(is_action_item=True, description="existing", confidence=0.9)
        }
        mock_notifier = MagicMock()

        notified_ids = alerting.scan_and_alert(
            conn, classifier=mock_classifier, notifier=mock_notifier
        )

        assert notified_ids == []
        mock_notifier.notify.assert_not_called()

    def test_notifier_failure_leaves_action_item_open_for_retry(self, conn):
        now_ms = int(time.time() * 1000)
        message_id = _insert_message(conn, ts=now_ms)

        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            message_id: ClassifierResult(is_action_item=True, description="please follow up", confidence=0.95)
        }
        failing_notifier = MagicMock()
        failing_notifier.notify.side_effect = RuntimeError("LINE push failed")

        notified_ids = alerting.scan_and_alert(
            conn, classifier=mock_classifier, notifier=failing_notifier
        )

        assert notified_ids == []
        count = conn.execute("SELECT COUNT(*) FROM action_items").fetchone()[0]
        assert count == 1

        row = conn.execute("SELECT * FROM action_items").fetchone()
        assert row["status"] == "open"

        # A later scan (with a working notifier) retries the still-open item.
        working_notifier = MagicMock()
        retried_ids = alerting.scan_and_alert(
            conn, classifier=mock_classifier, notifier=working_notifier
        )

        assert len(retried_ids) == 1
        working_notifier.notify.assert_called_once()
        item = action_items.get(conn, retried_ids[0])
        assert item["status"] == "notified"

    def test_dry_run_previews_positive_message_ids_without_mutating_or_notifying(self, conn):
        """Per QA review (HIGH): dry-run scans real data but must never
        create/transition action_items nor call the notifier.
        """
        now_ms = int(time.time() * 1000)
        message_id = _insert_message(conn, ts=now_ms)

        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            message_id: ClassifierResult(is_action_item=True, description="would follow up", confidence=0.9)
        }
        mock_notifier = MagicMock()

        preview_ids = alerting.scan_and_alert(
            conn, classifier=mock_classifier, notifier=mock_notifier, dry_run=True
        )

        assert preview_ids == [message_id]
        mock_notifier.notify.assert_not_called()

        count = conn.execute("SELECT COUNT(*) FROM action_items").fetchone()[0]
        assert count == 0

    def test_classified_message_is_not_reclassified_on_a_later_scan(self, conn):
        """Once a room's batch succeeds, its messages must be marked
        classified so a later scan (e.g. the next cron tick) does not send
        them to the LLM again -- this is the core guarantee replacing the
        old time-window approach.
        """
        now_ms = int(time.time() * 1000)
        message_id = _insert_message(conn, ts=now_ms)

        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            message_id: ClassifierResult(is_action_item=False, description=None, confidence=0.1)
        }
        mock_notifier = MagicMock()

        alerting.scan_and_alert(conn, classifier=mock_classifier, notifier=mock_notifier)
        alerting.scan_and_alert(conn, classifier=mock_classifier, notifier=mock_notifier)

        mock_classifier.classify_batch.assert_called_once()

        row = conn.execute("SELECT classified_at FROM messages WHERE id = ?", (message_id,)).fetchone()
        assert row["classified_at"] is not None

    def test_dry_run_never_marks_messages_classified(self, conn):
        """A dry run must never mark messages classified, or a real run
        afterwards would silently never see them again.
        """
        now_ms = int(time.time() * 1000)
        message_id = _insert_message(conn, ts=now_ms)

        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            message_id: ClassifierResult(is_action_item=False, description=None, confidence=0.1)
        }
        mock_notifier = MagicMock()

        alerting.scan_and_alert(conn, classifier=mock_classifier, notifier=mock_notifier, dry_run=True)

        row = conn.execute("SELECT classified_at FROM messages WHERE id = ?", (message_id,)).fetchone()
        assert row["classified_at"] is None

    def test_dry_run_does_not_retry_pre_existing_open_items(self, conn):
        now_ms = int(time.time() * 1000)
        message_id = _insert_message(conn, ts=now_ms)
        action_items.create_action_item(
            conn, message_id=message_id, room_id="G1", description="existing", detected_at=now_ms
        )

        mock_classifier = MagicMock()
        mock_classifier.classify_batch.return_value = {
            message_id: ClassifierResult(is_action_item=False, description=None, confidence=0.1)
        }
        mock_notifier = MagicMock()

        preview_ids = alerting.scan_and_alert(
            conn, classifier=mock_classifier, notifier=mock_notifier, dry_run=True
        )

        mock_notifier.notify.assert_not_called()
        row = conn.execute("SELECT * FROM action_items").fetchone()
        assert row["status"] == "open"
