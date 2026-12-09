"""Request dependencies: current user and workspace context (tenant scope)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from vap.api.security import SESSION_COOKIE, check_csrf, session_user_id
from vap.core.db import _app_sessions, set_tenant
from vap.models import Membership, Role, User, Workspace


async def db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One transaction per request as the RLS-restricted role; no tenant yet."""
    check_csrf(request)
    async with _app_sessions()() as session:
        await set_tenant(session, None, None)
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


DB = Annotated[AsyncSession, Depends(db_session)]


async def current_user(
    db: DB, vap_session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None
) -> User:
    user_id = await session_user_id(vap_session)
    if not user_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    await set_tenant(db, user.id, None)
    return user


CurrentUser = Annotated[User, Depends(current_user)]


@dataclass
class WorkspaceContext:
    db: AsyncSession
    user: User
    workspace: Workspace
    role: Role

    @property
    def workspace_id(self) -> uuid.UUID:
        return self.workspace.id

    async def commit(self) -> None:
        """Commit now (e.g. before handing ids to a job) and keep the tenant context."""
        await self.db.commit()
        await set_tenant(self.db, self.user.id, self.workspace_id)

    def require(self, role: Role) -> None:
        if not self.role.at_least(role):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires {role.value} role")


async def workspace_context(slug: str, db: DB, user: CurrentUser) -> WorkspaceContext:
    # RLS already limits this to workspaces the user belongs to; a slug of
    # another tenant is indistinguishable from one that doesn't exist (404).
    row = (
        await db.execute(
            select(Workspace, Membership.role)
            .join(Membership, Membership.workspace_id == Workspace.id)
            .where(Workspace.slug == slug, Membership.user_id == user.id)
        )
    ).first()
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
    ws, role = row
    await set_tenant(db, user.id, ws.id)
    return WorkspaceContext(db=db, user=user, workspace=ws, role=role)


WS = Annotated[WorkspaceContext, Depends(workspace_context)]


def require_role(role: Role):
    async def dep(ctx: WS) -> WorkspaceContext:
        ctx.require(role)
        return ctx

    return Depends(dep)
