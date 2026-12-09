from __future__ import annotations

import re
import secrets
import unicodedata
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from vap.api.audit import audit
from vap.api.deps import DB, WS, CurrentUser, WorkspaceContext, require_role
from vap.api.schemas import (
    AuditOut,
    InvitationCreated,
    InvitationIn,
    InvitationOut,
    InvitationPreview,
    MemberOut,
    MemberPatch,
    MyWorkspaceOut,
    WorkspaceIn,
    WorkspaceOut,
    WorkspacePatch,
)
from vap.api.security import token_hash
from vap.config import get_settings
from vap.core.db import set_tenant, system_session
from vap.core.ids import uuid7
from vap.models import AuditLog, Invitation, Membership, Role, User, Workspace

router = APIRouter(tags=["workspaces"])
INVITE_TTL = timedelta(days=7)


def slugify(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return (s or "workspace")[:48]


async def _on_workspace_created(db, ws: Workspace) -> None:
    """Hook for per-workspace defaults (business profile etc.), extended in later phases."""


@router.post("/workspaces", response_model=MyWorkspaceOut, status_code=201)
async def create_workspace(body: WorkspaceIn, db: DB, user: CurrentUser) -> dict:
    base = slugify(body.name)
    for attempt in range(5):
        ws_id = uuid7()
        slug = base if attempt == 0 else f"{base}-{secrets.token_hex(2)}"
        # Enter the new workspace's context so the RLS WITH CHECK allows the inserts.
        await set_tenant(db, user.id, ws_id)
        inserted = (
            await db.execute(
                pg_insert(Workspace)
                .values(
                    id=ws_id,
                    name=body.name.strip(),
                    slug=slug,
                    timezone=body.timezone,
                    industry=body.industry,
                    locale="en-US",
                    settings={},
                )
                .on_conflict_do_nothing(index_elements=["slug"])
                .returning(Workspace.id)
            )
        ).scalar_one_or_none()
        if inserted is None:  # slug taken
            continue
        ws = await db.get(Workspace, ws_id)
        db.add(Membership(workspace_id=ws.id, user_id=user.id, role=Role.owner))
        await db.flush()
        await _on_workspace_created(db, ws)
        ctx = WorkspaceContext(db=db, user=user, workspace=ws, role=Role.owner)
        audit(ctx, "workspace.created", "workspace", ws.id, name=ws.name)
        await db.flush()
        return {**WorkspaceOut.model_validate(ws).model_dump(), "role": Role.owner}
    raise HTTPException(status.HTTP_409_CONFLICT, "Could not allocate a workspace URL")


@router.get("/w/{slug}", response_model=MyWorkspaceOut)
async def get_workspace(ctx: WS) -> dict:
    return {**WorkspaceOut.model_validate(ctx.workspace).model_dump(), "role": ctx.role}


@router.patch("/w/{slug}", response_model=WorkspaceOut)
async def update_workspace(
    body: WorkspacePatch, ctx: WorkspaceContext = require_role(Role.admin)
) -> Workspace:
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(ctx.workspace, k, v)
    audit(ctx, "workspace.updated", "workspace", ctx.workspace_id, **changes)
    await ctx.db.flush()
    return ctx.workspace


# ---- members -----------------------------------------------------------------
@router.get("/w/{slug}/members", response_model=list[MemberOut])
async def list_members(ctx: WS) -> list[MemberOut]:
    rows = (
        await ctx.db.execute(
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.workspace_id == ctx.workspace_id)
            .order_by(Membership.created_at)
        )
    ).all()
    return [
        MemberOut(user_id=u.id, name=u.name, email=u.email, role=m.role, joined_at=m.created_at)
        for m, u in rows
    ]


async def _owner_count(ctx: WorkspaceContext) -> int:
    return (
        await ctx.db.execute(
            select(func.count())
            .select_from(Membership)
            .where(Membership.workspace_id == ctx.workspace_id, Membership.role == Role.owner)
        )
    ).scalar_one()


async def _get_member(ctx: WorkspaceContext, user_id: uuid.UUID) -> Membership:
    m = await ctx.db.get(Membership, (ctx.workspace_id, user_id))
    if not m:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    return m


@router.patch("/w/{slug}/members/{user_id}", response_model=MemberOut)
async def update_member(
    user_id: uuid.UUID, body: MemberPatch, ctx: WorkspaceContext = require_role(Role.admin)
) -> MemberOut:
    m = await _get_member(ctx, user_id)
    if Role.owner in (body.role, m.role) and ctx.role != Role.owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners can grant or change owners")
    if m.role == Role.owner and body.role != Role.owner and await _owner_count(ctx) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "A workspace needs at least one owner")
    old = m.role
    m.role = body.role
    audit(ctx, "member.role_changed", "user", user_id, old=old.value, new=body.role.value)
    await ctx.db.flush()
    u = await ctx.db.get(User, user_id)
    return MemberOut(user_id=u.id, name=u.name, email=u.email, role=m.role, joined_at=m.created_at)


@router.delete("/w/{slug}/members/{user_id}", status_code=204)
async def remove_member(user_id: uuid.UUID, ctx: WS) -> None:
    m = await _get_member(ctx, user_id)
    leaving_self = user_id == ctx.user.id
    if not leaving_self:
        ctx.require(Role.admin)
        if m.role == Role.owner and ctx.role != Role.owner:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners can remove owners")
    if m.role == Role.owner and await _owner_count(ctx) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "A workspace needs at least one owner")
    await ctx.db.delete(m)
    audit(ctx, "member.removed", "user", user_id, self=leaving_self)


# ---- invitations -------------------------------------------------------------
@router.get("/w/{slug}/invitations", response_model=list[InvitationOut])
async def list_invitations(ctx: WorkspaceContext = require_role(Role.admin)) -> list[Invitation]:
    rows = await ctx.db.execute(
        select(Invitation)
        .where(Invitation.workspace_id == ctx.workspace_id)
        .order_by(Invitation.created_at.desc())
    )
    return list(rows.scalars())


@router.post("/w/{slug}/invitations", response_model=InvitationCreated, status_code=201)
async def create_invitation(
    body: InvitationIn, ctx: WorkspaceContext = require_role(Role.admin)
) -> dict:
    if body.role == Role.owner and ctx.role != Role.owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners can invite owners")
    existing = (
        await ctx.db.execute(
            select(Membership)
            .join(User, User.id == Membership.user_id)
            .where(Membership.workspace_id == ctx.workspace_id, User.email == body.email.lower())
        )
    ).first()
    if existing:
        raise HTTPException(status.HTTP_409_CONFLICT, "Already a member")
    token = secrets.token_urlsafe(24)
    inv = Invitation(
        workspace_id=ctx.workspace_id,
        email=body.email.lower(),
        role=body.role,
        token_hash=token_hash(token),
        invited_by=ctx.user.id,
        expires_at=datetime.now(UTC) + INVITE_TTL,
    )
    ctx.db.add(inv)
    await ctx.db.flush()
    await ctx.db.refresh(inv)
    audit(ctx, "invitation.created", "invitation", inv.id, email=inv.email, role=inv.role.value)
    # Email delivery is out of scope: the inviter copies the link.
    url = f"{get_settings().public_url}/invite/{token}"
    return {**InvitationOut.model_validate(inv).model_dump(), "accept_url": url}


@router.delete("/w/{slug}/invitations/{invitation_id}", status_code=204)
async def revoke_invitation(
    invitation_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.admin)
) -> None:
    inv = await ctx.db.get(Invitation, invitation_id)
    if not inv or inv.workspace_id != ctx.workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
    inv.revoked_at = datetime.now(UTC)
    audit(ctx, "invitation.revoked", "invitation", inv.id)


async def _find_invitation(token: str) -> tuple[Invitation, Workspace] | None:
    # Cross-tenant by nature: the token is the only key. System session, read-only.
    async with system_session() as s:
        row = (
            await s.execute(
                select(Invitation, Workspace)
                .join(Workspace, Workspace.id == Invitation.workspace_id)
                .where(Invitation.token_hash == token_hash(token))
            )
        ).first()
        return (row[0], row[1]) if row else None


def _usable(inv: Invitation) -> bool:
    return not inv.accepted_at and not inv.revoked_at and inv.expires_at > datetime.now(UTC)


@router.get("/invitations/{token}", response_model=InvitationPreview)
async def preview_invitation(token: str) -> InvitationPreview:
    found = await _find_invitation(token)
    if not found or found[0].revoked_at or found[0].accepted_at:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
    inv, ws = found
    return InvitationPreview(
        workspace_name=ws.name, email=inv.email, role=inv.role, expired=not _usable(inv)
    )


@router.post("/invitations/{token}/accept", response_model=MyWorkspaceOut)
async def accept_invitation(token: str, user: CurrentUser, db: DB) -> dict:
    found = await _find_invitation(token)
    if not found or not _usable(found[0]):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found or expired")
    inv, ws = found
    if inv.email.lower() != user.email.lower():
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This invitation is for a different email")
    await set_tenant(db, user.id, ws.id)
    if not await db.get(Membership, (ws.id, user.id)):
        db.add(Membership(workspace_id=ws.id, user_id=user.id, role=inv.role))
    inv_row = await db.get(Invitation, inv.id)
    inv_row.accepted_at = datetime.now(UTC)
    db.add(
        AuditLog(
            workspace_id=ws.id,
            actor_user_id=user.id,
            action="invitation.accepted",
            target_type="invitation",
            target_id=str(inv.id),
            data={"role": inv.role.value},
        )
    )
    await db.flush()
    return {**WorkspaceOut.model_validate(ws).model_dump(), "role": inv.role}


@router.get("/w/{slug}/audit", response_model=list[AuditOut])
async def list_audit(
    limit: int = 100, ctx: WorkspaceContext = require_role(Role.admin)
) -> list[AuditLog]:
    rows = await ctx.db.execute(
        select(AuditLog)
        .where(AuditLog.workspace_id == ctx.workspace_id)
        .order_by(AuditLog.at.desc())
        .limit(min(limit, 500))
    )
    return list(rows.scalars())
