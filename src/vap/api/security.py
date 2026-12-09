"""Passwords, sessions, CSRF and rate limiting."""

from __future__ import annotations

import hashlib
import secrets
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import HTTPException, Request, status

from vap.config import get_settings
from vap.core.cache import get_redis

SESSION_COOKIE = "vap_session"
_hasher = PasswordHasher()
# A real hash to verify against when the email is unknown, so login timing
# doesn't reveal which emails have accounts.
_DUMMY_HASH = _hasher.hash("not-a-real-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, InvalidHashError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _session_key(token: str) -> str:
    return f"sess:{token_hash(token)}"


async def create_session(user_id: uuid.UUID) -> str:
    token = secrets.token_urlsafe(32)
    ttl = get_settings().session_ttl_days * 86400
    await get_redis().set(_session_key(token), str(user_id), ex=ttl)
    return token


async def session_user_id(token: str | None) -> uuid.UUID | None:
    if not token:
        return None
    r = get_redis()
    key = _session_key(token)
    value = await r.get(key)
    if not value:
        return None
    # Rolling expiry: active sessions stay alive.
    await r.expire(key, get_settings().session_ttl_days * 86400)
    return uuid.UUID(value)


async def delete_session(token: str | None) -> None:
    if token:
        await get_redis().delete(_session_key(token))


def set_session_cookie(response, token: str) -> None:
    s = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=s.session_ttl_days * 86400,
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def check_csrf(request: Request) -> None:
    """Mutations must carry a custom header. Browsers can't add one cross-site
    without a CORS preflight, which this API never approves."""
    if request.method in SAFE_METHODS:
        return
    if request.headers.get("x-requested-with") != "vap":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing X-Requested-With header")


async def rate_limit(key: str, limit: int, window_s: int) -> None:
    r = get_redis()
    k = f"rl:{key}"
    n = await r.incr(k)
    if n == 1:
        await r.expire(k, window_s)
    if n > limit:
        ttl = await r.ttl(k)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many attempts, try again later",
            headers={"Retry-After": str(max(ttl, 1))},
        )
