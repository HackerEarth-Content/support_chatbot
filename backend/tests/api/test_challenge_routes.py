"""Tests for the challenge admin routes' guards (no database needed)."""

from fastapi.testclient import TestClient

from core.config import settings
from main import app


def _admin(monkeypatch) -> dict[str, str]:
    monkeypatch.setattr(settings, "ADMIN_API_TOKEN", "a" * 32)
    monkeypatch.setattr(settings, "IDENTITY_HASH_KEY", "k" * 32)
    return {"Authorization": "Bearer " + "a" * 32, "X-Admin-Actor": "ops@example.com"}


def test_challenge_routes_need_the_admin_token(monkeypatch):
    client = TestClient(app)  # not entered: the lifespan (DB, scheduler) stays off
    _admin(monkeypatch)

    assert client.get("/v1/admin/challenges").status_code == 401
    assert client.post("/v1/admin/challenges", json={"url": "x"}).status_code == 401
    assert client.post("/v1/admin/challenges/1/refresh").status_code == 401
    assert client.put("/v1/admin/challenges/1/updates", json={"updates": "x"}).status_code == 401


def test_only_known_states_and_decisions_are_accepted(monkeypatch):
    client = TestClient(app)
    headers = _admin(monkeypatch)

    draft = client.put("/v1/admin/challenges/1/state", json={"state": "draft"}, headers=headers)
    assert draft.status_code == 422  # a challenge never goes back to draft
    publish = client.post("/v1/admin/challenges/1/versions/2/publish", headers=headers)
    assert publish.status_code == 422
    long_updates = {"updates": "x" * 2001}
    updates = client.put("/v1/admin/challenges/1/updates", json=long_updates, headers=headers)
    assert updates.status_code == 422
    assert client.post("/v1/admin/challenges", json={"url": ""}, headers=headers).status_code == 422
