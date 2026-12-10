"""arq worker: `vap-worker` (knowledge syncs, profile drafts, simulations,
post-call analysis, webhook deliveries)."""

from __future__ import annotations

from typing import Any

from arq.connections import RedisSettings
from arq.cron import cron
from arq.worker import Worker

from vap.config import get_settings
from vap.core import jobs


def _wrap(name: str):
    async def fn(ctx: dict[str, Any], **kwargs: Any) -> None:
        await jobs.REGISTRY[name](**kwargs)

    fn.__name__ = name
    fn.__qualname__ = name
    return fn


def worker_settings() -> dict[str, Any]:
    jobs._load()
    return {
        "functions": [_wrap(n) for n in jobs.REGISTRY],
        # Every minute: re-queue webhook deliveries whose retry is overdue.
        "cron_jobs": [
            cron(_wrap("retry_due_webhooks"), second=0, run_at_startup=True),
            # Writes Asterisk's workspace trunk file if missing or stale (e.g. a
            # fresh data volume); changes made in the app apply immediately.
            cron(_wrap("apply_trunks"), minute=0, second=30, run_at_startup=True),
        ],
        "redis_settings": RedisSettings.from_dsn(get_settings().redis_url),
        "max_jobs": 4,
        "job_timeout": 900,
        "keep_result": 3600,
    }


def main() -> None:
    from vap.knowledge.embed import get_embedder

    s = get_settings()
    if s.embedder == "fastembed":
        get_embedder(s)  # download/load the model before taking jobs
    Worker(**worker_settings()).run()


if __name__ == "__main__":
    main()
