"""Short-lived signed tokens (API -> voice runtime) for browser test calls."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from vap.config import get_settings


class TokenError(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _sig(body: str) -> str:
    key = get_settings().voice_token_secret.encode()
    return _b64(hmac.new(key, body.encode(), hashlib.sha256).digest())


def sign(claims: dict[str, Any], ttl_s: int = 120) -> str:
    body = _b64(json.dumps({**claims, "exp": int(time.time()) + ttl_s}).encode())
    return f"{body}.{_sig(body)}"


def verify(token: str) -> dict[str, Any]:
    try:
        body, sig = token.split(".", 1)
    except ValueError:
        raise TokenError("Malformed token") from None
    if not hmac.compare_digest(sig, _sig(body)):
        raise TokenError("Bad signature")
    claims = json.loads(_unb64(body))
    if claims.get("exp", 0) < time.time():
        raise TokenError("Token expired")
    return claims
