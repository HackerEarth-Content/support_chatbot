from fastapi.testclient import TestClient

from core.auth import caller_from_token
from core.config import settings
from main import app


def test_chat_token_only_in_development(monkeypatch):
    client = TestClient(app)  # lifespan off: no DB needed
    monkeypatch.setattr(settings, "CHAT_JWT_SECRET", "test-secret-" + "x" * 32)
    monkeypatch.setattr(settings, "IDENTITY_HASH_KEY", "test-hash-key")

    for environment in ("staging", "production"):
        monkeypatch.setattr(settings, "ENVIRONMENT", environment)
        assert client.post("/v1/dev/chat-token").status_code == 404

    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    response = client.post("/v1/dev/chat-token")
    assert response.status_code == 200
    caller = caller_from_token(
        response.json()["token"], settings.CHAT_JWT_SECRET, settings.IDENTITY_HASH_KEY
    )
    assert (caller.persona, caller.tenant_id) == ("community", None)  # the candidate bot
