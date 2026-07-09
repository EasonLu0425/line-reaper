"""LINE webhook signature verification.

hmac-sha256 + base64 + hmac.compare_digest for constant-time comparison.
Fails closed (returns False) for empty signature/secret.
"""

from __future__ import annotations

import base64
import hashlib
import hmac


def verify(body: bytes, signature: str, channel_secret: str) -> bool:
    """Return True if `signature` matches HMAC-SHA256(channel_secret, body).

    Must use hmac.compare_digest for constant-time comparison and must
    fail closed (return False) for empty signature/secret.
    """
    if not signature or not channel_secret:
        return False

    mac = hmac.new(channel_secret.encode("utf-8"), body, hashlib.sha256).digest()
    expected_signature = base64.b64encode(mac).decode("utf-8")

    return hmac.compare_digest(expected_signature, signature)
