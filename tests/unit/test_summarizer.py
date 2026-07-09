"""Unit tests for app.services.summarizer.summarize_room.

Added to close a coverage gap: summarizer.py had no direct test (unlike
ingestion.py/alerting.py/classifier.py, which are covered by their own
tests/unit files).
"""

from unittest.mock import MagicMock

from app.db.engine import get_connection, init_schema
from app.repositories import messages, rooms
from app.services import summarizer


class TestSummarizeRoom:
    def test_summarizes_messages_in_window_and_persists(self, tmp_path):
        db_path = tmp_path / "test.db"
        conn = get_connection(str(db_path))
        init_schema(conn)
        rooms.upsert_room(conn, room_id="G1", name="Team A", room_type="group", added_at=1000)
        messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice",
            ts=1500, type_="text", text="let's ship it", raw_json="{}",
        )

        fake_llm_call = MagicMock(return_value="- Team agreed to ship the release.")

        result = summarizer.summarize_room(conn, "G1", start=1000, end=2000, classifier=fake_llm_call)

        assert result == "- Team agreed to ship the release."
        fake_llm_call.assert_called_once()

        from app.repositories import summaries

        persisted = summaries.find_by_room(conn, "G1")
        assert len(persisted) == 1
        assert persisted[0]["summary_text"] == "- Team agreed to ship the release."

        conn.close()

    def test_no_messages_in_window_skips_llm_call_with_placeholder_text(self, tmp_path):
        db_path = tmp_path / "test.db"
        conn = get_connection(str(db_path))
        init_schema(conn)
        rooms.upsert_room(conn, room_id="G1", name="Team A", room_type="group", added_at=1000)

        fake_llm_call = MagicMock()

        result = summarizer.summarize_room(conn, "G1", start=1000, end=2000, classifier=fake_llm_call)

        assert result == "此區間內無訊息。"
        fake_llm_call.assert_not_called()

        conn.close()

    def test_non_string_llm_response_is_coerced_to_string(self, tmp_path):
        db_path = tmp_path / "test.db"
        conn = get_connection(str(db_path))
        init_schema(conn)
        rooms.upsert_room(conn, room_id="G1", name="Team A", room_type="group", added_at=1000)
        messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name=None,
            ts=1500, type_="text", text=None, raw_json="{}",
        )

        fake_llm_call = MagicMock(return_value=12345)

        result = summarizer.summarize_room(conn, "G1", start=1000, end=2000, classifier=fake_llm_call)

        assert result == "12345"

        conn.close()
