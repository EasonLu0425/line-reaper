"""Integration tests for the manager 1:1 query feature at POST /webhook.

RED phase: app/services/query.py is a stub (raises NotImplementedError) and
app/api/webhook.py has not been wired up to call it yet, so the "positive
path" tests below (background task scheduled, LLM answer replied via
LineClient.reply_text) are expected to FAIL until the feature is
implemented. The "negative path" tests (non-manager DM / group message
never triggers the LLM) describe an invariant that must hold both before
and after implementation, and additionally guard against regressing the
existing "webhook must respond in <1s / never call the LLM synchronously"
requirement covered by tests/integration/test_webhook.py.
"""

import base64
import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db.engine import get_connection
from app.line.client import LineClient
from app.main import app
from app.repositories import manager as manager_repo

MANAGER_USER_ID = "U-MANAGER-QUERY-1"
STRANGER_USER_ID = "U-STRANGER-QUERY-1"

MANAGER_QUERY_PAYLOAD = {
    "events": [
        {
            "type": "message",
            "timestamp": 1719300000000,
            "source": {"type": "user", "userId": MANAGER_USER_ID},
            "replyToken": "reply-token-query-1",
            "message": {"id": "M-Q-1", "type": "text", "text": "目前有什麼要處理的？"},
        }
    ]
}

NON_MANAGER_DM_PAYLOAD = {
    "events": [
        {
            "type": "message",
            "timestamp": 1719300000000,
            "source": {"type": "user", "userId": STRANGER_USER_ID},
            "replyToken": "reply-token-stranger",
            "message": {"id": "M-Q-2", "type": "text", "text": "目前有什麼要處理的？"},
        }
    ]
}

GROUP_QUERY_PAYLOAD = {
    "events": [
        {
            "type": "message",
            "timestamp": 1719300000000,
            "source": {"type": "group", "groupId": "G-QUERY", "userId": MANAGER_USER_ID},
            "replyToken": "reply-token-group",
            "message": {"id": "M-Q-3", "type": "text", "text": "目前有什麼要處理的？"},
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
    get_settings.cache_clear()

    conn = get_connection(str(tmp_path / "test.db"))
    manager_repo.upsert_manager_profile(
        conn, line_user_id=MANAGER_USER_ID, display_name="Manager One", registered_at=1000
    )
    conn.close()

    yield TestClient(app, raise_server_exceptions=False)
    get_settings.cache_clear()


def _post(client: TestClient, payload: dict):
    body = json.dumps(payload).encode("utf-8")
    signature = _sign(body, "test-secret")
    return client.post(
        "/webhook",
        content=body,
        headers={"X-Line-Signature": signature, "Content-Type": "application/json"},
    )


class TestManagerQuerySchedulesBackgroundTask:
    def test_manager_1on1_query_returns_200_and_schedules_background_task(self, client):
        with patch.object(BackgroundTasks, "add_task") as mock_add_task:
            response = _post(client, MANAGER_QUERY_PAYLOAD)

        assert response.status_code == 200
        mock_add_task.assert_called_once()

    def test_manager_1on1_query_eventually_replies_via_line_client(self, client):
        with patch("app.services.classifier.default_llm_call") as mock_default_llm_call, patch.object(
            LineClient, "reply_text"
        ) as mock_reply_text:
            mock_default_llm_call.return_value = MagicMock(
                return_value="目前有 2 項待辦事項需要處理。"
            )

            response = _post(client, MANAGER_QUERY_PAYLOAD)

        assert response.status_code == 200
        mock_reply_text.assert_called_once()
        args, kwargs = mock_reply_text.call_args
        called_reply_token = args[0] if args else kwargs.get("reply_token")
        assert called_reply_token == "reply-token-query-1"

    def test_manager_1on1_query_build_context_failure_still_returns_200_and_does_not_crash(
        self, client
    ):
        # Manager query no longer calls the LLM (see app/api/webhook.py
        # _run_manager_query docstring) -- it replies with the raw
        # build_query_context() text directly. The realistic failure to
        # guard against here is that context-building itself blows up (DB
        # error, etc.); the background task must swallow it, and no
        # (real or mocked) LINE reply should be attempted.
        with patch(
            "app.services.query.build_query_context", side_effect=RuntimeError("boom")
        ) as mock_build_context, patch.object(LineClient, "reply_text") as mock_reply_text:
            response = _post(client, MANAGER_QUERY_PAYLOAD)

        assert response.status_code == 200
        mock_build_context.assert_called_once()
        mock_reply_text.assert_not_called()

    def test_manager_1on1_query_line_reply_failure_still_returns_200_and_does_not_crash(
        self, client
    ):
        # If the LINE reply push itself fails (expired reply token, LINE API
        # error), the background task must swallow it rather than crash.
        with patch.object(
            LineClient, "reply_text", side_effect=Exception("LINE API unavailable")
        ) as mock_reply_text:
            response = _post(client, MANAGER_QUERY_PAYLOAD)

        assert response.status_code == 200
        mock_reply_text.assert_called_once()


class TestNonManagerQueryNeverTriggersLLM:
    def test_non_manager_1on1_message_never_calls_llm(self, client):
        with patch("app.services.classifier.default_llm_call") as mock_default_llm_call:
            response = _post(client, NON_MANAGER_DM_PAYLOAD)

        assert response.status_code == 200
        mock_default_llm_call.assert_not_called()

    def test_manager_message_in_group_never_calls_llm(self, client):
        with patch("app.services.classifier.default_llm_call") as mock_default_llm_call:
            response = _post(client, GROUP_QUERY_PAYLOAD)

        assert response.status_code == 200
        mock_default_llm_call.assert_not_called()
