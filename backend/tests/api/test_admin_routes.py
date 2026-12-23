"""Tests for the admin token check on /v1/admin (no database needed)."""

from fastapi.testclient import TestClient

from core.config import settings
from main import app


def test_admin_routes_need_configuration_and_the_exact_token(monkeypatch):
    client = TestClient(app)  # not entered as a context manager: the lifespan (DB, sync) stays off
    body = {"conversation_id": "00000000-0000-0000-0000-000000000000"}

    monkeypatch.setattr(settings, "ADMIN_API_TOKEN", "")
    assert client.post("/v1/admin/erasures", json=body).status_code == 503

    monkeypatch.setattr(settings, "ADMIN_API_TOKEN", "a" * 32)
    monkeypatch.setattr(settings, "IDENTITY_HASH_KEY", "k" * 32)
    assert client.post("/v1/admin/erasures", json=body).status_code == 401
    wrong = {"Authorization": "Bearer " + "b" * 32}
    assert client.post("/v1/admin/erasures", json=body, headers=wrong).status_code == 401
    chat_style = {"Authorization": "Bearer " + "a" * 31}
    assert client.post("/v1/admin/erasures", json=body, headers=chat_style).status_code == 401


def test_changes_need_a_valid_actor_for_the_audit_log(monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(settings, "ADMIN_API_TOKEN", "a" * 32)
    monkeypatch.setattr(settings, "IDENTITY_HASH_KEY", "k" * 32)
    token = {"Authorization": "Bearer " + "a" * 32}
    body = {"mode": "normal"}
    assert client.put("/v1/admin/mode", json=body, headers=token).status_code == 422
    bad_actor = token | {"X-Admin-Actor": "not-an-email"}
    assert client.put("/v1/admin/mode", json=body, headers=bad_actor).status_code == 422


def test_cors_preflight_allows_the_widgets_put(monkeypatch):
    from starlette.middleware.cors import CORSMiddleware

    cors = next(m for m in app.user_middleware if m.cls is CORSMiddleware)
    assert {"PUT", "DELETE"} <= set(cors.kwargs["allow_methods"])
    assert "X-Admin-Actor" in cors.kwargs["allow_headers"]


def test_settings_routes_reject_unknown_names_and_out_of_range_values(monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(settings, "ADMIN_API_TOKEN", "a" * 32)
    monkeypatch.setattr(settings, "IDENTITY_HASH_KEY", "k" * 32)
    headers = {"Authorization": "Bearer " + "a" * 32, "X-Admin-Actor": "ops@example.com"}
    unknown = client.put("/v1/admin/settings/AGENT_MODEL", json={"value": 1}, headers=headers)
    assert unknown.status_code == 404  # models and secrets are not editable here
    too_high = client.put(
        "/v1/admin/settings/GROUNDING_SAMPLE_RATE", json={"value": 2}, headers=headers
    )
    assert too_high.status_code == 422
    assert client.delete("/v1/admin/settings/ADMIN_API_TOKEN", headers=headers).status_code == 404
