"""Integration test for GET /healthz.

Added to close a coverage gap: no existing test exercised the health
endpoint at all.
"""

from fastapi.testclient import TestClient

from app.main import app


def test_healthz_returns_ok():
    client = TestClient(app)

    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
