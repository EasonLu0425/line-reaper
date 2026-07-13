"""Integration tests for POST /webhook.

Uses FastAPI's TestClient. `raise_server_exceptions=False` so that any
unexpected unhandled exception surfaces as a 500 response (assertion
failure) rather than an uncaught test error.
"""

import base64
import hashlib
import hmac
import json
import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app

SAMPLE_PAYLOAD = {
    "events": [
        {
            "type": "message",
            "timestamp": 1719300000000,
            "source": {"type": "group", "groupId": "G123", "userId": "U123"},
            "replyToken": "reply-token-abc",
            "message": {"id": "M1", "type": "text", "text": "hello"},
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


class TestWebhookEndpoint:
    def test_valid_signature_returns_200_and_persists_message(self, client, tmp_path):
        body = json.dumps(SAMPLE_PAYLOAD).encode("utf-8")
        signature = _sign(body, "test-secret")

        response = client.post(
            "/webhook",
            content=body,
            headers={"X-Line-Signature": signature, "Content-Type": "application/json"},
        )

        assert response.status_code == 200
        db_path = tmp_path / "test.db"
        assert db_path.exists()

    def test_invalid_signature_returns_400_and_does_not_persist(self, client, tmp_path):
        body = json.dumps(SAMPLE_PAYLOAD).encode("utf-8")

        response = client.post(
            "/webhook",
            content=body,
            headers={"X-Line-Signature": "bad-signature", "Content-Type": "application/json"},
        )

        assert response.status_code == 400
        db_path = tmp_path / "test.db"
        assert not db_path.exists()

    def test_webhook_never_calls_classifier(self, client):
        body = json.dumps(SAMPLE_PAYLOAD).encode("utf-8")
        signature = _sign(body, "test-secret")

        with patch("app.services.classifier.BatchClassifier.classify_batch") as mock_classify_batch:
            client.post(
                "/webhook",
                content=body,
                headers={"X-Line-Signature": signature, "Content-Type": "application/json"},
            )

            mock_classify_batch.assert_not_called()

    def test_responds_within_one_second(self, client):
        body = json.dumps(SAMPLE_PAYLOAD).encode("utf-8")
        signature = _sign(body, "test-secret")

        start = time.monotonic()
        client.post(
            "/webhook",
            content=body,
            headers={"X-Line-Signature": signature, "Content-Type": "application/json"},
        )
        elapsed = time.monotonic() - start

        assert elapsed < 1.0
