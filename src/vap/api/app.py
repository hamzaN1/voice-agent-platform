"""FastAPI control plane."""

from __future__ import annotations

from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from vap.api.routers import (
    analytics,
    auth,
    conversations,
    employees,
    knowledge,
    sims,
    telephony,
    workspaces,
)
from vap.config import get_settings
from vap.core.db import dispose


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    await dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Virtual Employees API",
        version="0.2.0",
        lifespan=lifespan,
        # Everything lives under /api so the Next.js app can proxy it same-origin.
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )
    for r in (
        auth.router,
        workspaces.router,
        employees.router,
        conversations.router,
        knowledge.router,
        sims.router,
        analytics.router,
        telephony.router,
    ):
        app.include_router(r, prefix="/api")

    @app.get("/api/health", tags=["meta"])
    async def health() -> dict:
        return {"ok": True}

    return app


app = create_app()


def main() -> None:
    s = get_settings()
    uvicorn.run("vap.api.app:app", host=s.api_bind, port=s.api_port, proxy_headers=True)
