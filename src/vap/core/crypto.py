"""Workspace secrets at rest (webhook signing secrets, SIP trunk passwords).

Fernet (AES-128-CBC + HMAC-SHA256) with ``SECRETS_KEY``. Without a key,
development falls back to one derived from the voice-token secret and logs a
warning; production should set its own (``Fernet.generate_key()``).
"""

from __future__ import annotations

import base64
import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from loguru import logger

from vap.config import get_settings


@lru_cache
def _fernet() -> Fernet:
    s = get_settings()
    key = s.secrets_key
    if not key:
        logger.warning("SECRETS_KEY is not set; deriving a development key")
        key = base64.urlsafe_b64encode(
            hashlib.sha256(s.voice_token_secret.encode()).digest()
        ).decode()
    return Fernet(key.encode())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise ValueError("Secret can't be decrypted (was SECRETS_KEY changed?)") from e
