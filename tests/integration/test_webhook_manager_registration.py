"""Integration tests for manager self-registration at POST /webhook.

SECURITY regression suite: FOLLOW ("add as friend") is a public,
unauthenticated action any stranger can take, so it must NEVER
auto-register a manager_profile (previously it did -- see the SECURITY
note in app.services.ingestion's module docstring and
app.services.query.is_manager_registration_attempt / register_manager).

Registration now requires a 1:1 DM whose text is exactly the shared
`MANAGER_REGISTRATION_SECRET`. These tests cover:
- FOLLOW never calls manager.upsert_manager_profile.
- The correct secret registers the sender and lets them subsequently
  trigger the manager-query feature.
- The wrong secret (or any other normal message) neither registers the
  sender nor is misdetected as a manager query -- it falls through to
  normal ingestion, unchanged.
"""

import base64
import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db.engine import get_connection
from app.line.client import LineClient
from app.main import app
from app.repositories import manager as manager_repo

REGISTRATION_SECRET = "sesame-open-1234"

NEW_MANAGER_USER_ID = "U-NEW-MANAGER-1"
STRANGER_USER_ID = "U-STRANGER-REG-1"
FOLLOWER_USER_ID = "U-NEW-FOLLOWER-1"


def _dm_payload(*, user_id: str, text: str, reply_token: str, message_id: str) -> dict:
    return {
        "events": [
            {
                "type": "message",
                "timestamp": 1719300000000,
                "source": {"type": "user", "userId": user_id},
                "replyToken": reply_token,
                "message": {"id": message_id, "type": "text", "text": text},
            }
        ]
    }


FOLLOW_PAYLOAD = {
    "events": [
        {
            "type": "follow",
            "timestamp": 1719300000000,
            "source": {"type": "user", "userId": FOLLOWER_USER_ID},
            "replyToken": "reply-token-follow-1",
        }
    ]
}


def _sign(body: bytes, secret: str) -> str:
    mac = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    return base64.b64encode(mac).decode("utf-8")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_SECRET", "test-secret")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake-token")
    monkeypatch.setenv("MANAGER_REGISTRATION_SECRET", REGISTRATION_SECRET)
    get_settings.cache_clear()

    db_path = str(tmp_path / "test.db")
    yield TestClient(app, raise_server_exceptions=False), db_path
    get_settings.cache_clear()


def _post(client: TestClient, payload: dict):
    body = json.dumps(payload).encode("utf-8")
    signature = _sign(body, "test-secret")
    return client.post(
        "/webhook",
        content=body,
        headers={"X-Line-Signature": signature, "Content-Type": "application/json"},
    )


class TestFollowNeverAutoRegisters:
    def test_follow_event_does_not_call_upsert_manager_profile(self, client):
        test_client, _db_path = client

        with patch.object(manager_repo, "upsert_manager_profile") as mock_upsert:
            response = _post(test_client, FOLLOW_PAYLOAD)

        assert response.status_code == 200
        assert mock_upsert.call_count == 0


class TestCorrectSecretRegisters:
    def test_correct_secret_registers_sender_as_manager(self, client):
        test_client, db_path = client
        payload = _dm_payload(
            user_id=NEW_MANAGER_USER_ID,
            text=REGISTRATION_SECRET,
            reply_token="reply-token-reg-1",
            message_id="M-REG-1",
        )

        response = _post(test_client, payload)

        assert response.status_code == 200
        conn = get_connection(db_path)
        try:
            profile = manager_repo.get_manager_profile(conn, NEW_MANAGER_USER_ID)
        finally:
            conn.close()
        assert profile is not None

    def test_registration_sends_confirmation_reply(self, client):
        test_client, _db_path = client
        payload = _dm_payload(
            user_id=NEW_MANAGER_USER_ID,
            text=REGISTRATION_SECRET,
            reply_token="reply-token-reg-2",
            message_id="M-REG-2",
        )

        with patch.object(LineClient, "reply_text") as mock_reply_text:
            response = _post(test_client, payload)

        assert response.status_code == 200
        mock_reply_text.assert_called_once()
        args, kwargs = mock_reply_text.call_args
        called_reply_token = args[0] if args else kwargs.get("reply_token")
        assert called_reply_token == "reply-token-reg-2"

    def test_registered_sender_can_then_trigger_manager_query(self, client):
        test_client, _db_path = client
        registration_payload = _dm_payload(
            user_id=NEW_MANAGER_USER_ID,
            text=REGISTRATION_SECRET,
            reply_token="reply-token-reg-3",
            message_id="M-REG-3",
        )
        _post(test_client, registration_payload)

        query_payload = _dm_payload(
            user_id=NEW_MANAGER_USER_ID,
            text="目前有什麼要處理的？",
            reply_token="reply-token-query-after-reg",
            message_id="M-Q-AFTER-REG",
        )

        with patch(
            "app.services.classifier.default_llm_call"
        ) as mock_default_llm_call, patch.object(LineClient, "reply_text") as mock_reply_text:
            mock_default_llm_call.return_value = MagicMock(return_value="目前沒有待處理事項。")
            response = _post(test_client, query_payload)

        assert response.status_code == 200
        mock_reply_text.assert_called_once()


class TestWrongSecretDoesNotRegister:
    def test_wrong_secret_does_not_register_and_is_not_treated_as_query(self, client):
        test_client, db_path = client
        payload = _dm_payload(
            user_id=STRANGER_USER_ID,
            text="this-is-not-the-secret",
            reply_token="reply-token-wrong-1",
            message_id="M-WRONG-1",
        )

        with patch("app.services.classifier.default_llm_call") as mock_default_llm_call:
            response = _post(test_client, payload)

        assert response.status_code == 200
        mock_default_llm_call.assert_not_called()

        conn = get_connection(db_path)
        try:
            profile = manager_repo.get_manager_profile(conn, STRANGER_USER_ID)
        finally:
            conn.close()
        assert profile is None

    def test_normal_dm_falls_through_to_ingestion_unchanged(self, client):
        test_client, db_path = client
        payload = _dm_payload(
            user_id=STRANGER_USER_ID,
            text="just saying hi",
            reply_token="reply-token-normal-1",
            message_id="M-NORMAL-1",
        )

        response = _post(test_client, payload)

        assert response.status_code == 200
        conn = get_connection(db_path)
        try:
            row = conn.execute(
                "SELECT * FROM messages WHERE line_message_id = 'M-NORMAL-1'"
            ).fetchone()
        finally:
            conn.close()
        assert row is not None
        assert row["text"] == "just saying hi"
