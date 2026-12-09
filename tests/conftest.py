"""Shared fixtures.

Postgres/Dragonfly-backed tests (marked ``db``) use the ``vap_test`` database
and Dragonfly DB 15. They are skipped when Postgres isn't reachable, unless
``VAP_REQUIRE_DB=1`` (set in CI), in which case they fail.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

PG_PORT = int(os.environ.get("TEST_POSTGRES_PORT", "5442"))
os.environ.setdefault("DATABASE_URL", f"postgresql+asyncpg://vap:vap@127.0.0.1:{PG_PORT}/vap_test")
os.environ.setdefault(
    "APP_DATABASE_URL", f"postgresql+asyncpg://vap_app:vap_app@127.0.0.1:{PG_PORT}/vap_test"
)
os.environ.setdefault(
    "REDIS_URL", f"redis://127.0.0.1:{os.environ.get('TEST_REDIS_PORT', '6389')}/15"
)
os.environ.setdefault(
    "QDRANT_URL", f"http://127.0.0.1:{os.environ.get('TEST_QDRANT_PORT', '6343')}"
)
os.environ.setdefault("VOICE_TOKEN_SECRET", "test-secret")
# Knowledge: lexical embedder (no model download), a separate collection, jobs awaited inline.
os.environ.setdefault("EMBEDDER", "hash")
os.environ.setdefault("QDRANT_COLLECTION", "knowledge_test")
os.environ.setdefault("JOBS_MODE", "sync")
os.environ.setdefault("ANTHROPIC_API_KEY", "")
# Recordings and other files go to a scratch directory, not the repo's data/.
os.environ.setdefault("VAP_DATA_DIR", tempfile.mkdtemp(prefix="vap-test-"))

ROOT = Path(__file__).resolve().parents[1]


def _pg_up() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PG_PORT), timeout=0.5):
            return True
    except OSError:
        return False


def pytest_collection_modifyitems(config, items):
    if _pg_up():
        return
    if os.environ.get("VAP_REQUIRE_DB") == "1":
        raise pytest.UsageError(f"VAP_REQUIRE_DB=1 but Postgres isn't reachable on {PG_PORT}")
    skip = pytest.mark.skip(reason=f"Postgres not reachable on 127.0.0.1:{PG_PORT}")
    for item in items:
        if "db" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def migrated_db():
    env = {**os.environ, "MIGRATIONS_DATABASE_URL": os.environ["DATABASE_URL"]}
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env, check=True
    )


@pytest.fixture
async def clean_db(migrated_db):
    """Empty every table and the test cache DB; reset engines per event loop."""
    from sqlalchemy import text

    from vap.core import cache, db
    from vap.models import Base

    async with db.system_session() as s:
        names = ", ".join(t.name for t in Base.metadata.sorted_tables)
        await s.execute(text(f"TRUNCATE {names} CASCADE"))
    await cache.get_redis().flushdb()
    yield
    await db.dispose()
    await cache.get_redis().aclose()
    cache.get_redis.cache_clear()


@pytest.fixture
async def client(clean_db):
    import httpx

    from vap.api.app import create_app

    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", headers={"X-Requested-With": "vap"}
    ) as c:
        yield c


@pytest.fixture
def make_client(clean_db):
    """Factory for extra independent clients (separate cookie jars = separate users)."""
    import httpx

    from vap.api.app import create_app

    app = create_app()
    clients: list[httpx.AsyncClient] = []

    def make() -> httpx.AsyncClient:
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Requested-With": "vap"},
        )
        clients.append(c)
        return c

    yield make
    # closed by the event loop teardown; httpx ASGI clients hold no sockets


async def signup(c, name: str, email: str, password: str = "correct-horse-battery") -> dict:
    r = await c.post("/api/auth/signup", json={"name": name, "email": email, "password": password})
    assert r.status_code == 201, r.text
    return r.json()


async def new_workspace(c, name: str, **kw) -> dict:
    r = await c.post("/api/workspaces", json={"name": name, **kw})
    assert r.status_code == 201, r.text
    return r.json()
