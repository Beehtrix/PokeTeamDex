"""JWT helpers after the python-jose → PyJWT swap (#340)."""
import base64
import hashlib
import hmac
import json
import time

import jwt
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.core.config import settings
from app.core.deps import get_current_user
from app.core.security import create_access_token, decode_access_token


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _hs256_token(payload: dict, key: str) -> str:
    """Hand-built HS256 JWT — the standard format python-jose issued, so
    tokens already held by clients must still decode."""
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = _b64(json.dumps(payload).encode())
    sig = hmac.new(key.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest()
    return f"{header}.{body}.{_b64(sig)}"


def test_round_trip_returns_subject():
    assert decode_access_token(create_access_token("42")) == "42"


def test_existing_hs256_tokens_still_decode():
    token = _hs256_token({"sub": "7", "exp": int(time.time()) + 600}, settings.secret_key)
    assert decode_access_token(token) == "7"


def test_expired_token_rejected():
    token = _hs256_token({"sub": "7", "exp": int(time.time()) - 10}, settings.secret_key)
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_access_token(token)


def test_wrong_key_rejected():
    token = _hs256_token({"sub": "7", "exp": int(time.time()) + 600}, "not-the-secret")
    with pytest.raises(jwt.InvalidSignatureError):
        decode_access_token(token)


def test_alg_none_rejected():
    header = _b64(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    body = _b64(json.dumps({"sub": "7", "exp": int(time.time()) + 600}).encode())
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(f"{header}.{body}.")


def test_other_algorithm_rejected():
    token = jwt.encode(
        {"sub": "7", "exp": int(time.time()) + 600},
        settings.secret_key + "-padding-to-64-bytes" * 4,
        algorithm="HS512",
    )
    with pytest.raises(jwt.InvalidAlgorithmError):
        decode_access_token(token)


@pytest.mark.asyncio
@pytest.mark.parametrize("token", [
    "garbage",
    _hs256_token({"exp": int(time.time()) + 600}, settings.secret_key),  # no sub
    _hs256_token({"sub": "abc", "exp": int(time.time()) + 600}, settings.secret_key),  # non-int sub
])
async def test_get_current_user_returns_401_for_bad_tokens(token):
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    with pytest.raises(HTTPException) as exc:
        await get_current_user(creds, db=None)
    assert exc.value.status_code == 401
