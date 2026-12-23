"""Tests for the session token contract."""

import time

import jwt
import pytest

from core.auth import caller_from_token

_SECRET = "test-secret-at-least-32-bytes-long-000"


def _token(secret: str = _SECRET, **claims) -> str:
    base = {"exp": int(time.time()) + 60, "sub": "session-1"}
    return jwt.encode(base | claims, secret, algorithm="HS256")


def test_valid_token_gives_hashed_identity():
    caller = caller_from_token(_token(), _SECRET, "hash-key")

    assert len(caller.user_hash) == 64 and "session-1" not in caller.user_hash


@pytest.mark.parametrize(
    "token",
    [
        _token(secret="another-secret-at-least-32-bytes-long"),  # forged
        _token(exp=int(time.time()) - 1),  # expired
        jwt.encode({"sub": "session-1"}, _SECRET, algorithm="HS256"),  # never expires
    ],
)
def test_invalid_tokens_are_rejected(token):
    with pytest.raises(ValueError):
        caller_from_token(token, _SECRET, "hash-key")


def test_user_hash_is_keyed():
    from core.auth import identity_hash

    assert identity_hash("user:u1", "k1") != identity_hash("user:u1", "k2")
    assert caller_from_token(_token(), _SECRET, "k1").user_hash == identity_hash(
        "user:session-1", "k1"
    )
