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


async def enqueue(name: str, defer: float | None = None, **kwargs: Any) -> None:
    """Run job `name` now or after `defer` seconds. In sync mode (tests) deferred
    jobs are not run: tests drive retries explicitly."""
    _load()
    fn = REGISTRY[name]
    mode = get_settings().jobs_mode
    if mode == "sync":
        if not defer:
            await fn(**kwargs)
    elif mode == "inline":

        async def run():
            try:
                if defer:
                    await asyncio.sleep(defer)
                await fn(**kwargs)
            except Exception:
                logger.exception(f"Job {name} failed")

        t = asyncio.create_task(run())
        _tasks.add(t)
        t.add_done_callback(_tasks.discard)
    else:
        from datetime import timedelta

        pool = await _arq_pool()
        await pool.enqueue_job(
            name, _defer_by=timedelta(seconds=defer) if defer else None, **kwargs
        )


def _load() -> None:
    """Import modules that define jobs (registration happens at import)."""
    import vap.analytics.service
    import vap.knowledge.service
    import vap.sims.service
    import vap.telephony.trunks
    import vap.webhooks  # noqa: F401
