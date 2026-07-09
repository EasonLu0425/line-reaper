"""Unit tests for app.line.signature.verify (RED phase -- expected to FAIL)."""

import base64
import hashlib
import hmac

from app.line.signature import verify


def _sign(body: bytes, secret: str) -> str:
    mac = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    return base64.b64encode(mac).decode("utf-8")


class TestVerifySignature:
    def test_valid_signature_returns_true(self):
        secret = "test-channel-secret"
        body = b'{"events": []}'
        signature = _sign(body, secret)

        assert verify(body, signature, secret) is True

    def test_invalid_signature_returns_false(self):
        secret = "test-channel-secret"
        body = b'{"events": []}'
        bad_signature = _sign(body, "wrong-secret")

        assert verify(body, bad_signature, secret) is False

    def test_tampered_body_returns_false(self):
        secret = "test-channel-secret"
        signature = _sign(b'{"events": []}', secret)

        assert verify(b'{"events": [1]}', signature, secret) is False

    def test_empty_body_with_valid_signature_returns_true(self):
        secret = "test-channel-secret"
        body = b""
        signature = _sign(body, secret)

        assert verify(body, signature, secret) is True

    def test_empty_secret_returns_false(self):
        body = b'{"events": []}'
        signature = _sign(body, "")

        assert verify(body, signature, "") is False

    def test_empty_signature_returns_false(self):
        secret = "test-channel-secret"
        body = b'{"events": []}'

        assert verify(body, "", secret) is False
