"""A workspace's own phone line: its SIP trunk and the numbers (DIDs) that
reach its employees. Admins only; the trunk password is write-only."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from vap.api.audit import audit
from vap.api.deps import WS, WorkspaceContext, require_role
from vap.core.crypto import encrypt
from vap.core.jobs import enqueue
from vap.models import Employee, PhoneEndpoint, Role, SipTrunk
from vap.telephony.trunks import TrunkError, e164_digits, valid_host, valid_secret, valid_username

router = APIRouter(tags=["telephony"])


class TrunkIn(BaseModel):
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=5060, ge=1, le=65535)
    transport: Literal["udp", "tcp"] = "udp"
    username: str = Field(min_length=1, max_length=80)
    # Required when creating; leave out to keep the current one.
    password: str | None = Field(default=None, max_length=128)
    register: bool = True
    caller_id: str | None = Field(default=None, max_length=32)
    active: bool = True


class TrunkOut(BaseModel):
    host: str
    port: int
    transport: str
    username: str
    register: bool
    caller_id: str | None
    active: bool
    endpoint: str
    applied_at: datetime | None
    apply_error: str | None


def _trunk_out(t: SipTrunk) -> TrunkOut:
    return TrunkOut(
        host=t.host,
        port=t.port,
        transport=t.transport,
        username=t.username,
        register=t.register,
        caller_id=t.caller_id,
        active=t.active,
        endpoint=t.endpoint,
        applied_at=t.applied_at,
        apply_error=t.apply_error,
    )


def _bad(e: TrunkError) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e))


async def _apply(ctx: WorkspaceContext) -> None:
    await ctx.commit()  # the job reads committed rows
    await enqueue("apply_trunks")


@router.get("/w/{slug}/sip-trunk", response_model=TrunkOut | None)
async def get_trunk(ctx: WorkspaceContext = require_role(Role.admin)) -> TrunkOut | None:
    t = (await ctx.db.execute(select(SipTrunk))).scalar_one_or_none()
    if t:
        await ctx.db.refresh(t)
    return _trunk_out(t) if t else None


@router.put("/w/{slug}/sip-trunk", response_model=TrunkOut)
async def put_trunk(body: TrunkIn, ctx: WorkspaceContext = require_role(Role.admin)) -> TrunkOut:
    try:
        host, username = valid_host(body.host), valid_username(body.username)
        password = valid_secret(body.password) if body.password else None
        caller_id = e164_digits(body.caller_id) if body.caller_id else None
    except TrunkError as e:
        raise _bad(e) from None
    t = (await ctx.db.execute(select(SipTrunk))).scalar_one_or_none()
    if t is None:
        if not password:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Enter the trunk password")
        t = SipTrunk(workspace_id=ctx.workspace_id, password_enc=encrypt(password))
        ctx.db.add(t)
    elif password:
        t.password_enc = encrypt(password)
    t.host, t.port, t.transport, t.username = host, body.port, body.transport, username
    t.register, t.caller_id, t.active = body.register, caller_id, body.active
    t.apply_error = None
    await ctx.db.flush()
    audit(
        ctx,
        "sip_trunk.saved",
        "sip_trunk",
        t.id,
        host=host,
        port=body.port,
        transport=body.transport,
        username=username,
        password_changed=bool(password),
        active=body.active,
    )
    out = _trunk_out(t)
    await _apply(ctx)
    return out


@router.delete("/w/{slug}/sip-trunk", status_code=204)
async def delete_trunk(ctx: WorkspaceContext = require_role(Role.admin)) -> Response:
    t = (await ctx.db.execute(select(SipTrunk))).scalar_one_or_none()
    if t:
        audit(ctx, "sip_trunk.deleted", "sip_trunk", t.id, host=t.host)
        await ctx.db.delete(t)
        await _apply(ctx)
    return Response(status_code=204)


# -- phone numbers --------------------------------------------------------------------
class NumberIn(BaseModel):
    number: str = Field(min_length=7, max_length=32)
    employee_id: uuid.UUID | None = None


class NumberPatch(BaseModel):
    employee_id: uuid.UUID | None


class NumberOut(BaseModel):
    id: uuid.UUID
    kind: Literal["did", "extension"]
    number: str
    employee_id: uuid.UUID | None


def _number_out(p: PhoneEndpoint) -> NumberOut:
    return NumberOut(id=p.id, kind=p.kind, number=p.value, employee_id=p.employee_id)  # type: ignore[arg-type]


async def _check_employee(ctx: WorkspaceContext, employee_id: uuid.UUID | None) -> None:
    if employee_id and not await ctx.db.get(Employee, employee_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")


@router.get("/w/{slug}/phone-numbers", response_model=list[NumberOut])
async def list_numbers(ctx: WS) -> list[NumberOut]:
    rows = await ctx.db.execute(
        select(PhoneEndpoint).order_by(PhoneEndpoint.kind, PhoneEndpoint.value)
    )
    return [_number_out(p) for p in rows.scalars()]


@router.post("/w/{slug}/phone-numbers", response_model=NumberOut, status_code=201)
async def add_number(body: NumberIn, ctx: WorkspaceContext = require_role(Role.admin)) -> NumberOut:
    try:
        value = e164_digits(body.number)
    except TrunkError as e:
        raise _bad(e) from None
    await _check_employee(ctx, body.employee_id)
    p = PhoneEndpoint(
        workspace_id=ctx.workspace_id, kind="did", value=value, employee_id=body.employee_id
    )
    ctx.db.add(p)
    try:
        await ctx.db.flush()
    except IntegrityError:
        # Numbers are global (one carrier route each); don't say whose it is.
        raise HTTPException(status.HTTP_409_CONFLICT, "That number is already in use") from None
    audit(ctx, "phone_number.added", "phone_number", p.id, number=value)
    return _number_out(p)


async def _did(ctx: WorkspaceContext, number_id: uuid.UUID) -> PhoneEndpoint:
    p = await ctx.db.get(PhoneEndpoint, number_id)
    if not p or p.kind != "did":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Number not found")
    return p


@router.patch("/w/{slug}/phone-numbers/{number_id}", response_model=NumberOut)
async def assign_number(
    number_id: uuid.UUID, body: NumberPatch, ctx: WorkspaceContext = require_role(Role.admin)
) -> NumberOut:
    p = await _did(ctx, number_id)
    await _check_employee(ctx, body.employee_id)
    p.employee_id = body.employee_id
    audit(
        ctx,
        "phone_number.assigned",
        "phone_number",
        p.id,
        employee_id=str(body.employee_id) if body.employee_id else None,
    )
    await ctx.db.flush()
    return _number_out(p)


@router.delete("/w/{slug}/phone-numbers/{number_id}", status_code=204)
async def remove_number(
    number_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.admin)
) -> Response:
    p = await _did(ctx, number_id)
    audit(ctx, "phone_number.removed", "phone_number", p.id, number=p.value)
    await ctx.db.execute(delete(PhoneEndpoint).where(PhoneEndpoint.id == p.id))
    return Response(status_code=204)
