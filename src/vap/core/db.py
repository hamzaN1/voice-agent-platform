"""Database engines and tenant-scoped sessions.

Two engines:

* ``app``: connects as ``vap_app``. Row-level security applies. Every
  session opened with :func:`tenant_session` sets ``app.user_id`` and
  ``app.workspace_id`` for the transaction, and the RLS policies only show
  rows of that workspace. This is the default for all request handling.
* ``system``: connects as the schema owner (RLS does not apply). Used only
  for operations that are inherently cross-tenant: sign-up, accepting an
  invitation, routing an incoming call to its workspace, and background jobs
  that iterate over workspaces. Call sites are few and named ``system_*``.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import cache

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from vap.config import get_settings


@cache
def app_engine() -> AsyncEngine:
    return create_async_engine(get_settings().app_database_url, pool_size=10, pool_pre_ping=True)


@cache
def system_engine() -> AsyncEngine:
    return create_async_engine(get_settings().database_url, pool_size=5, pool_pre_ping=True)


@cache
def _app_sessions() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(app_engine(), expire_on_commit=False)


@cache
def _system_sessions() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(system_engine(), expire_on_commit=False)


async def set_tenant(
    session: AsyncSession, user_id: uuid.UUID | None, workspace_id: uuid.UUID | None
) -> None:
    """Set the RLS context for the current transaction (SET LOCAL semantics)."""
    await session.execute(
        text(
            "SELECT set_config('app.user_id', :u, true), set_config('app.workspace_id', :w, true)"
        ),
        {"u": str(user_id) if user_id else "", "w": str(workspace_id) if workspace_id else ""},
    )


@asynccontextmanager
async def tenant_session(
    user_id: uuid.UUID | None = None, workspace_id: uuid.UUID | None = None
) -> AsyncIterator[AsyncSession]:
    """A transaction as the RLS-restricted app role, scoped to one workspace."""
    async with _app_sessions()() as session, session.begin():
        await set_tenant(session, user_id, workspace_id)
        yield session


@asynccontextmanager
async def system_session() -> AsyncIterator[AsyncSession]:
    """A transaction as the schema owner: bypasses RLS. Use sparingly."""
    async with _system_sessions()() as session, session.begin():
        yield session


async def dispose() -> None:
    for fn in (app_engine, system_engine):
        if fn.cache_info().currsize:
            await fn().dispose()
            fn.cache_clear()
    _app_sessions.cache_clear()
    _system_sessions.cache_clear()
