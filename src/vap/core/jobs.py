"""Background jobs: arq worker in production, in-process for dev, awaited in tests."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from loguru import logger

from vap.config import get_settings

JobFn = Callable[..., Awaitable[Any]]
REGISTRY: dict[str, JobFn] = {}
_tasks: set[asyncio.Task] = set()
_pool = None


def job(fn: JobFn) -> JobFn:
    """Register a coroutine (keyword arguments only, JSON-friendly values)."""
    REGISTRY[fn.__name__] = fn
    return fn


async def _arq_pool():
    global _pool
    if _pool is None:
        from arq import create_pool
        from arq.connections import RedisSettings

        _pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    return _pool


async def enqueue(name: str, **kwargs: Any) -> None:
    _load()
    fn = REGISTRY[name]
    mode = get_settings().jobs_mode
    if mode == "sync":
        await fn(**kwargs)
    elif mode == "inline":

        async def run():
            try:
                await fn(**kwargs)
            except Exception:
                logger.exception(f"Job {name} failed")

        t = asyncio.create_task(run())
        _tasks.add(t)
        t.add_done_callback(_tasks.discard)
    else:
        await (await _arq_pool()).enqueue_job(name, **kwargs)


def _load() -> None:
    """Import modules that define jobs (registration happens at import)."""
    import vap.knowledge.service
    import vap.sims.service  # noqa: F401
