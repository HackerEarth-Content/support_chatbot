"""Tests for the chat token contract."""

import time

import jwt
import pytest

from core.auth import caller_from_token
from core.orm import Persona

_SECRET = "test-secret-at-least-32-bytes-long-000"


def _token(secret: str = _SECRET, **claims) -> str:
    base = {"sub": "user-1", "persona": "recruiter", "channel": "platform", "tenant_id": "acme"}
    return jwt.encode({"exp": int(time.time()) + 60, **base, **claims}, secret, algorithm="HS256")


def test_valid_token_gives_hashed_identity():
    caller = caller_from_token(_token(), _SECRET, "hash-key")

    assert caller.persona == Persona.RECRUITER
    assert caller.tenant_id == "acme"
    assert len(caller.user_hash) == 64 and "user-1" not in caller.user_hash


@pytest.mark.parametrize(
    "token",
    [
        _token(secret="another-secret-at-least-32-bytes-long"),  # forged
        _token(exp=int(time.time()) - 1),  # expired
        _token(persona="superuser"),  # unknown persona
        _token(tenant_id=None),  # customer without tenant
        _token(persona="community", channel="community_page"),  # community with tenant
        _token(email="not-an-email"),
        _token(email=["a@b.co"]),
    ],
)
def test_invalid_tokens_are_rejected(token):
    with pytest.raises(ValueError):
        caller_from_token(token, _SECRET, "hash-key")


def test_user_hash_is_keyed():
    from core.auth import identity_hash

    assert identity_hash("user:u1", "k1") != identity_hash("user:u1", "k2")
    assert caller_from_token(_token(), _SECRET, "k1").user_hash == identity_hash(
        "user:user-1", "k1"
    )


def test_email_is_kept_for_the_handoff_ticket_and_never_printed():
    customer = caller_from_token(_token(email="ravi@acme.com"), _SECRET, "hash-key")
    candidate = caller_from_token(
        _token(persona="community", channel="community_page", tenant_id=None, email="c@d.co"),
        _SECRET,
        "hash-key",
    )

    assert customer.email == "ravi@acme.com" and "ravi" not in repr(customer)
    assert candidate.email == "c@d.co" and "c@d.co" not in repr(candidate)
