"""Alembic environment. Runs as the schema owner (DATABASE_URL), sync driver."""

from __future__ import annotations

import os

from alembic import context
from sqlalchemy import create_engine, pool

from vap.config import get_settings
from vap.models import Base

target_metadata = Base.metadata


def _url() -> str:
    url = os.environ.get("MIGRATIONS_DATABASE_URL") or get_settings().database_url
    return url.replace("+asyncpg", "+psycopg")


def run_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
