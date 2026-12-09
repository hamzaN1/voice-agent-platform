"""Dragonfly (Redis protocol) client."""

from __future__ import annotations

from functools import cache

import redis.asyncio as redis

from vap.config import get_settings


@cache
def get_redis() -> redis.Redis:
    return redis.from_url(get_settings().redis_url, decode_responses=True)
