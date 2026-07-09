"""Unit tests for app.services.query -- manager 1:1 "what needs attention" queries.

RED phase: app/services/query.py is currently a stub (every function raises
NotImplementedError). These tests describe the target behavior for:
- is_manager_query: gating the query trigger to 1:1 DMs from registered
  managers only.
- build_query_context: assembling real DB data (open action items + latest
  summaries) into LLM context, never fabricating an empty-string context.
- answer_manager_query: prompting the LLM with that context and returning
  its free-form text answer.

They are expected to FAIL until app/services/query.py is implemented.
"""

from unittest.mock import MagicMock

import pytest

from app.db.engine import get_connection, init_schema
from app.models.domain import DomainEvent, DomainEventType
from app.repositories import action_items, manager, messages, rooms, summaries
from app.services import query

MANAGER_ID = "U-MANAGER-1"
STRANGER_ID = "U-STRANGER-1"
REGISTRATION_SECRET = "the-shared-secret"


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "test.db"
    connection = get_connection(str(db_path))
    init_schema(connection)
    manager.upsert_manager_profile(
        connection, line_user_id=MANAGER_ID, display_name="Manager One", registered_at=1000
    )
    yield connection
    connection.close()


def _message_event(*, room_id=None, user_id: str, text: str = "目前有什麼要處理的？") -> DomainEvent:
    return DomainEvent(
        type=DomainEventType.MESSAGE,
        room_id=room_id,
        room_type="user" if room_id is None else "group",
        user_id=user_id,
        ts=1000,
        message_type="text",
        text=text,
        reply_token="reply-token-1",
        raw={},
    )


class TestIsManagerQuery:
    def test_registered_manager_1on1_message_returns_true(self, conn):
        event = _message_event(room_id=None, user_id=MANAGER_ID)

        assert query.is_manager_query(event, conn) is True

    def test_non_manager_1on1_message_returns_false(self, conn):
        event = _message_event(room_id=None, user_id=STRANGER_ID)

        assert query.is_manager_query(event, conn) is False

    def test_group_message_returns_false_even_for_random_content(self, conn):
        event = _message_event(room_id="G1", user_id=STRANGER_ID)

        assert query.is_manager_query(event, conn) is False

    def test_manager_message_in_group_returns_false(self, conn):
        # A registered manager posting in a group chat (not a 1:1 DM) must
        # NOT trigger the query path.
        event = _message_event(room_id="G1", user_id=MANAGER_ID)

        assert query.is_manager_query(event, conn) is False

    def test_non_message_event_returns_false(self, conn):
        event = DomainEvent(
            type=DomainEventType.FOLLOW,
            room_id=None,
            user_id=MANAGER_ID,
            ts=1000,
            raw={},
        )

        assert query.is_manager_query(event, conn) is False


class TestIsManagerRegistrationAttempt:
    """SECURITY regression coverage: FOLLOW must never auto-register a
    manager (see app.services.ingestion's SECURITY note). Registration is
    now gated on a 1:1 DM containing the exact shared secret.
    """

    def test_stranger_dm_with_correct_secret_returns_true(self, conn):
        event = _message_event(room_id=None, user_id=STRANGER_ID, text=REGISTRATION_SECRET)

        assert (
            query.is_manager_registration_attempt(event, conn, REGISTRATION_SECRET) is True
        )

    def test_stranger_dm_with_wrong_secret_returns_false(self, conn):
        event = _message_event(room_id=None, user_id=STRANGER_ID, text="not-the-secret")

        assert query.is_manager_registration_attempt(event, conn, REGISTRATION_SECRET) is False

    def test_normal_query_message_is_not_treated_as_registration(self, conn):
        event = _message_event(room_id=None, user_id=STRANGER_ID)

        assert query.is_manager_registration_attempt(event, conn, REGISTRATION_SECRET) is False

    def test_already_registered_manager_returns_false(self, conn):
        # An already-registered manager sending the secret again must not
        # be (re-)treated as a registration attempt.
        event = _message_event(room_id=None, user_id=MANAGER_ID, text=REGISTRATION_SECRET)

        assert query.is_manager_registration_attempt(event, conn, REGISTRATION_SECRET) is False

    def test_group_message_with_correct_secret_returns_false(self, conn):
        event = _message_event(room_id="G1", user_id=STRANGER_ID, text=REGISTRATION_SECRET)

        assert query.is_manager_registration_attempt(event, conn, REGISTRATION_SECRET) is False

    def test_non_message_event_returns_false(self, conn):
        event = DomainEvent(
            type=DomainEventType.FOLLOW, room_id=None, user_id=STRANGER_ID, ts=1000, raw={}
        )

        assert query.is_manager_registration_attempt(event, conn, REGISTRATION_SECRET) is False

    def test_unset_secret_always_returns_false(self, conn):
        # Fails closed: an empty/unconfigured secret must never match,
        # even against an empty-text message.
        event = _message_event(room_id=None, user_id=STRANGER_ID, text="")

        assert query.is_manager_registration_attempt(event, conn, "") is False


class TestRegisterManager:
    def test_registers_user_as_manager(self, conn):
        event = _message_event(room_id=None, user_id=STRANGER_ID, text=REGISTRATION_SECRET)

        query.register_manager(event, conn)

        profile = manager.get_manager_profile(conn, STRANGER_ID)
        assert profile is not None

    def test_registered_user_can_then_trigger_manager_query(self, conn):
        event = _message_event(room_id=None, user_id=STRANGER_ID, text=REGISTRATION_SECRET)
        query.register_manager(event, conn)

        follow_up = _message_event(room_id=None, user_id=STRANGER_ID)

        assert query.is_manager_query(follow_up, conn) is True


class TestBuildQueryContext:
    def test_includes_open_action_items_with_room_name(self, conn):
        rooms.upsert_room(conn, room_id="G1", name="業務一組", room_type="group", added_at=1000)
        message_id = messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice",
            ts=1000, type_="text", text="need approval", raw_json="{}",
        )
        action_items.create_action_item(
            conn, message_id=message_id, room_id="G1",
            description="需要簽核採購單", detected_at=1500,
        )

        context = query.build_query_context(conn)

        assert "業務一組" in context
        assert "需要簽核採購單" in context

    def test_no_open_action_items_returns_explicit_empty_state_text(self, conn):
        context = query.build_query_context(conn)

        assert context != ""
        assert "目前沒有待處理事項" in context

    def test_resolved_action_items_are_excluded_from_open_context(self, conn):
        rooms.upsert_room(conn, room_id="G1", name="業務一組", room_type="group", added_at=1000)
        message_id = messages.insert_message(
            conn, room_id="G1", user_id="U1", user_name="Alice",
            ts=1000, type_="text", text="already handled", raw_json="{}",
        )
        item_id = action_items.create_action_item(
            conn, message_id=message_id, room_id="G1",
            description="已處理的舊待辦", detected_at=1500,
        )
        action_items.transition(conn, item_id, from_status="open", to_status="notified")
        action_items.transition(conn, item_id, from_status="notified", to_status="resolved")

        context = query.build_query_context(conn)

        assert "已處理的舊待辦" not in context
        assert "目前沒有待處理事項" in context

    def test_includes_latest_summary_when_present(self, conn):
        rooms.upsert_room(conn, room_id="G2", name="行銷組", room_type="group", added_at=1000)
        summaries.create_summary(
            conn, room_id="G2", period_start=1000, period_end=2000,
            summary_text="本週完成活動企劃初稿", generated_at=2000,
        )

        context = query.build_query_context(conn)

        assert "本週完成活動企劃初稿" in context


class TestAnswerManagerQuery:
    def test_includes_context_in_prompt_and_returns_llm_output(self):
        fake_llm_call = MagicMock(return_value="目前有 1 項待辦：需要簽核採購單。")
        context = "開放中的待辦事項:\n- [業務一組] 需要簽核採購單"

        result = query.answer_manager_query(context, fake_llm_call)

        assert result == "目前有 1 項待辦：需要簽核採購單。"
        fake_llm_call.assert_called_once()
        prompt_arg = fake_llm_call.call_args[0][0]
        assert context in prompt_arg

    def test_empty_state_context_is_still_passed_through_to_llm(self):
        fake_llm_call = MagicMock(return_value="目前沒有待處理事項，可以休息一下。")
        context = "目前沒有待處理事項。"

        result = query.answer_manager_query(context, fake_llm_call)

        assert result == "目前沒有待處理事項，可以休息一下。"
        prompt_arg = fake_llm_call.call_args[0][0]
        assert context in prompt_arg

    def test_propagates_llm_call_exception(self):
        # A distinct exception type (rather than RuntimeError) is used here
        # deliberately: NotImplementedError (raised by the current stub) is
        # itself a RuntimeError subclass, so asserting on RuntimeError would
        # pass "for free" against the unimplemented stub instead of failing
        # RED as intended.
        class _LlmBoom(Exception):
            pass

        failing_llm_call = MagicMock(side_effect=_LlmBoom("llm exploded"))

        with pytest.raises(_LlmBoom):
            query.answer_manager_query("some context", failing_llm_call)
