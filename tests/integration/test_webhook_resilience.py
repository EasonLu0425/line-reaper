"""Integration tests for POST /webhook resilience and 1:1 message handling.

Added per code review:
1. A 1:1 message event (source.type == "user", no groupId/roomId) must be
   persisted (not crash the whole request) via the synthetic per-user room.
2. A single malformed/failing event in a batch must not fail the other
   events in the same webhook delivery (per-event try/except isolation).
"""

import base64
import hashlib
import hmac
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app

ONE_ON_ONE_PAYLOAD = {
    "events": [
        {
            "type": "message",
            "timestamp": 1719300000000,
            "source": {"type": "user", "userId": "U999"},
            "replyToken": "reply-token-dm",
            "message": {"id": "M-DM-1", "type": "text", "text": "私訊主管的問題"},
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
    get_settings.cache_clear()
    yield TestClient(app, raise_server_exceptions=False)
    get_settings.cache_clear()


class TestWebhookDirectMessage:
    def test_one_on_one_message_event_returns_200_and_persists(self, client, tmp_path):
        body = json.dumps(ONE_ON_ONE_PAYLOAD).encode("utf-8")
        signature = _sign(body, "test-secret")

        response = client.post(
            "/webhook",
            content=body,
            headers={"X-Line-Signature": signature, "Content-Type": "application/json"},
        )

        assert response.status_code == 200

        from app.db.engine import get_connection

        conn = get_connection(str(tmp_path / "test.db"))
        row = conn.execute("SELECT * FROM messages WHERE room_id = 'user:U999'").fetchone()
        assert row is not None
        assert row["text"] == "私訊主管的問題"
        conn.close()


class TestWebhookPerEventIsolation:
    def test_one_failing_event_does_not_prevent_others_from_being_persisted(self, client, tmp_path):
        payload = {
            "events": [
                {
                    "type": "message",
                    "timestamp": 1719300000000,
                    "source": {"type": "group", "groupId": "G1", "userId": "U1"},
                    "message": {"id": "M-OK-1", "type": "text", "text": "first message"},
                },
                {
                    "type": "message",
                    "timestamp": 1719300001000,
                    "source": {"type": "group", "groupId": "G2", "userId": "U2"},
                    "message": {"id": "M-OK-2", "type": "text", "text": "second message"},
                },
            ]
        }
        body = json.dumps(payload).encode("utf-8")
        signature = _sign(body, "test-secret")

        # Force the first event's ingestion to blow up, simulating an
        # unexpected persistence failure, while the second event ingests
        # normally.
        real_handle = __import__("app.services.ingestion", fromlist=["handle"]).handle
        call_count = {"n": 0}

        def flaky_handle(conn, event, channel_access_token=""):
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise RuntimeError("simulated ingestion failure")
            return real_handle(conn, event, channel_access_token)

        with patch("app.api.webhook.ingestion.handle", side_effect=flaky_handle):
            response = client.post(
                "/webhook",
                content=body,
                headers={"X-Line-Signature": signature, "Content-Type": "application/json"},
            )

        assert response.status_code == 200

        from app.db.engine import get_connection

        conn = get_connection(str(tmp_path / "test.db"))
        row = conn.execute(
            "SELECT * FROM messages WHERE line_message_id = 'M-OK-2'"
        ).fetchone()
        assert row is not None
        conn.close()
