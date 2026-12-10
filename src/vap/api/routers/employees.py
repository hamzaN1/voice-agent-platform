"""Virtual Employees: templates, business profile, employees, versions, test calls."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from vap.api.audit import audit
from vap.api.deps import WS, WorkspaceContext, require_role
from vap.core import tokens
from vap.core.db import system_session
from vap.employees.compiler import compile_employee
from vap.employees.config import SKILL_TYPES, VOICES, EmployeeConfig
from vap.employees.presets import PRESETS, preset_profile
from vap.employees.profile import BusinessProfile
from vap.employees.templates import TEMPLATES, get_template
from vap.models import (
    BusinessProfileRow,
    Employee,
    EmployeeStatus,
    EmployeeVersion,
    PhoneEndpoint,
    Role,
)
from vap.voice.setup import invalidate_published

router = APIRouter(tags=["employees"])
EXT_RANGE = (7000, 7999)


# ---- schemas -------------------------------------------------------------------
class RoleTemplateOut(BaseModel):
    key: str
    name: str
    tagline: str
    description: str
    default_config: EmployeeConfig


class VoiceOut(BaseModel):
    id: str
    label: str


class ProfileOut(BaseModel):
    profile: BusinessProfile
    sources: dict[str, Any]
    updated_at: datetime | None


class EmployeeCreate(BaseModel):
    role: str
    name: str | None = Field(default=None, max_length=80)
    config: EmployeeConfig | None = None


class EmployeePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    config: EmployeeConfig | None = None
    status: Literal["live", "paused"] | None = None


class VersionSummary(BaseModel):
    id: uuid.UUID
    version: int
    notes: str | None
    published_by: uuid.UUID | None
    published_at: datetime


class VersionOut(VersionSummary):
    config: EmployeeConfig
    profile: BusinessProfile
    compiled_prompt: str
    tools: list[dict[str, Any]]


class EmployeeSummary(BaseModel):
    id: uuid.UUID
    name: str
    role: str
    status: EmployeeStatus
    extension: str | None
    published_version: int | None
    has_unpublished_changes: bool
    updated_at: datetime


class EmployeeOut(EmployeeSummary):
    config: EmployeeConfig
    problems: list[str]
    profile_changed_since_publish: bool


class PreviewOut(BaseModel):
    greeting: str
    system_prompt: str
    tools: list[dict[str, Any]]


class PublishIn(BaseModel):
    notes: str | None = Field(default=None, max_length=500)


class TestCallIn(BaseModel):
    target: Literal["draft", "published"] = "draft"


class TestCallOut(BaseModel):
    token: str
    offer_url: str
    expires_in: int


# ---- catalog (no workspace) ----------------------------------------------------
@router.get("/roles", response_model=list[RoleTemplateOut])
async def list_roles() -> list[RoleTemplateOut]:
    return [
        RoleTemplateOut(
            key=t.key,
            name=t.name,
            tagline=t.tagline,
            description=t.description,
            default_config=t.default_config(),
        )
        for t in TEMPLATES.values()
    ]


@router.get("/voices", response_model=list[VoiceOut])
async def list_voices() -> list[VoiceOut]:
    return [VoiceOut(id=k, label=v) for k, v in VOICES.items()]


@router.get("/presets", response_model=dict[str, BusinessProfile])
async def list_presets() -> dict[str, BusinessProfile]:
    return {k: preset_profile(k) for k in PRESETS}  # type: ignore[misc]


# ---- business profile -------------------------------------------------------------
async def get_profile(ctx: WorkspaceContext) -> tuple[BusinessProfile, BusinessProfileRow | None]:
    row = await ctx.db.get(BusinessProfileRow, ctx.workspace_id)
    return BusinessProfile.model_validate(row.profile if row else {}), row


@router.get("/w/{slug}/profile", response_model=ProfileOut)
async def read_profile(ctx: WS) -> ProfileOut:
    profile, row = await get_profile(ctx)
    return ProfileOut(
        profile=profile, sources=row.sources if row else {}, updated_at=row and row.updated_at
    )


@router.put("/w/{slug}/profile", response_model=ProfileOut)
async def write_profile(
    body: BusinessProfile, ctx: WorkspaceContext = require_role(Role.editor)
) -> ProfileOut:
    data = body.model_dump(mode="json")
    await ctx.db.execute(
        pg_insert(BusinessProfileRow)
        .values(workspace_id=ctx.workspace_id, profile=data, sources={})
        .on_conflict_do_update(
            index_elements=["workspace_id"], set_={"profile": data, "updated_at": func.now()}
        )
    )
    audit(ctx, "profile.updated", "workspace", ctx.workspace_id)
    await ctx.db.flush()
    row = await ctx.db.get(BusinessProfileRow, ctx.workspace_id)
    await ctx.db.refresh(row)
    return ProfileOut(profile=body, sources=row.sources, updated_at=row.updated_at)


# ---- employees ----------------------------------------------------------------------
async def _extension_map(ctx: WorkspaceContext) -> dict[uuid.UUID, str]:
    rows = await ctx.db.execute(
        select(PhoneEndpoint.employee_id, PhoneEndpoint.value).where(
            PhoneEndpoint.workspace_id == ctx.workspace_id, PhoneEndpoint.kind == "extension"
        )
    )
    return {e: v for e, v in rows.all() if e}


async def _allocate_extension(ctx: WorkspaceContext, employee_id: uuid.UUID) -> str:
    """Lowest free 7xxx extension. Extensions are global (one Asterisk), so the
    lookup of taken numbers is cross-tenant; the insert is tenant-scoped."""
    for _ in range(5):
        async with system_session() as s:
            taken = set(
                (
                    await s.execute(
                        select(PhoneEndpoint.value).where(PhoneEndpoint.kind == "extension")
                    )
                ).scalars()
            )
        free = next(
            (str(n) for n in range(EXT_RANGE[0], EXT_RANGE[1] + 1) if str(n) not in taken), None
        )
        if free is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "No free extensions left")
        res = await ctx.db.execute(
            pg_insert(PhoneEndpoint)
            .values(
                id=uuid.uuid4(),
                workspace_id=ctx.workspace_id,
                kind="extension",
                value=free,
                employee_id=employee_id,
            )
            .on_conflict_do_nothing(index_elements=["value"])
            .returning(PhoneEndpoint.value)
        )
        if res.scalar_one_or_none():
            return free
    raise HTTPException(status.HTTP_409_CONFLICT, "Could not allocate an extension, try again")


async def _get_employee(ctx: WorkspaceContext, employee_id: uuid.UUID) -> Employee:
    emp = await ctx.db.get(Employee, employee_id)
    if not emp or emp.workspace_id != ctx.workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")
    return emp


async def _published(ctx: WorkspaceContext, emp: Employee) -> EmployeeVersion | None:
    return (
        await ctx.db.get(EmployeeVersion, emp.published_version_id)
        if emp.published_version_id
        else None
    )


def _summary(emp: Employee, ext: str | None, ver: EmployeeVersion | None) -> dict[str, Any]:
    return {
        "id": emp.id,
        "name": emp.name,
        "role": emp.role,
        "status": emp.status,
        "extension": ext,
        "published_version": ver.version if ver else None,
        "has_unpublished_changes": ver is None or ver.config != emp.draft_config,
        "updated_at": emp.updated_at,
    }


async def _detail(ctx: WorkspaceContext, emp: Employee) -> EmployeeOut:
    ver = await _published(ctx, emp)
    profile, _ = await get_profile(ctx)
    config = EmployeeConfig.model_validate(emp.draft_config)
    ext = (await _extension_map(ctx)).get(emp.id)
    return EmployeeOut(
        **_summary(emp, ext, ver),
        config=config,
        problems=config.validate_for_publish(profile),
        profile_changed_since_publish=bool(ver) and ver.profile != profile.model_dump(mode="json"),
    )


@router.get("/w/{slug}/employees", response_model=list[EmployeeSummary])
async def list_employees(ctx: WS) -> list[dict[str, Any]]:
    rows = (
        await ctx.db.execute(
            select(Employee, EmployeeVersion)
            .outerjoin(EmployeeVersion, EmployeeVersion.id == Employee.published_version_id)
            .where(Employee.workspace_id == ctx.workspace_id)
            .order_by(Employee.created_at)
        )
    ).all()
    exts = await _extension_map(ctx)
    return [_summary(e, exts.get(e.id), v) for e, v in rows]


@router.post("/w/{slug}/employees", response_model=EmployeeOut, status_code=201)
async def create_employee(
    body: EmployeeCreate, ctx: WorkspaceContext = require_role(Role.editor)
) -> EmployeeOut:
    try:
        template = get_template(body.role)
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    config = body.config or template.default_config()
    if config.role != template.key:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Config role mismatch")
    if body.name:
        config.persona.name = body.name
    emp = Employee(
        workspace_id=ctx.workspace_id,
        name=config.persona.name,
        role=template.key,
        status=EmployeeStatus.draft,
        draft_config=config.model_dump(mode="json"),
        created_by=ctx.user.id,
    )
    ctx.db.add(emp)
    await ctx.db.flush()
    await _allocate_extension(ctx, emp.id)
    audit(ctx, "employee.created", "employee", emp.id, name=emp.name, role=emp.role)
    await ctx.db.flush()
    await ctx.db.refresh(emp)
    return await _detail(ctx, emp)


@router.get("/w/{slug}/employees/{employee_id}", response_model=EmployeeOut)
async def get_employee(employee_id: uuid.UUID, ctx: WS) -> EmployeeOut:
    return await _detail(ctx, await _get_employee(ctx, employee_id))


@router.patch("/w/{slug}/employees/{employee_id}", response_model=EmployeeOut)
async def update_employee(
    employee_id: uuid.UUID, body: EmployeePatch, ctx: WorkspaceContext = require_role(Role.editor)
) -> EmployeeOut:
    emp = await _get_employee(ctx, employee_id)
    changes: dict[str, Any] = {}
    if body.config is not None:
        if body.config.role != emp.role:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Can't change the role")
        emp.draft_config = body.config.model_dump(mode="json")
        emp.name = body.config.persona.name
        changes["config"] = True
    if body.name is not None:
        emp.name = body.name
        cfg = dict(emp.draft_config)
        cfg["persona"] = {**cfg["persona"], "name": body.name}
        emp.draft_config = cfg
        changes["renamed_to"] = body.name
    if body.status is not None:
        if emp.published_version_id is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Publish the employee first")
        emp.status = EmployeeStatus(body.status)
        changes["status"] = body.status
        await invalidate_published(ctx.workspace_id, emp.id)
    audit(ctx, "employee.updated", "employee", emp.id, name=emp.name, **changes)
    await ctx.db.flush()
    await ctx.db.refresh(emp)
    return await _detail(ctx, emp)


@router.delete("/w/{slug}/employees/{employee_id}", status_code=204)
async def delete_employee(
    employee_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.admin)
) -> None:
    emp = await _get_employee(ctx, employee_id)
    # Its extension goes with it; phone numbers stay, unassigned (FK: SET NULL).
    await ctx.db.execute(
        delete(PhoneEndpoint).where(
            PhoneEndpoint.employee_id == emp.id, PhoneEndpoint.kind == "extension"
        )
    )
    emp.published_version_id = None
    await ctx.db.flush()
    await ctx.db.delete(emp)
    audit(ctx, "employee.deleted", "employee", employee_id, name=emp.name)
    await invalidate_published(ctx.workspace_id, employee_id)


@router.get("/w/{slug}/employees/{employee_id}/preview", response_model=PreviewOut)
async def preview_employee(employee_id: uuid.UUID, ctx: WS) -> PreviewOut:
    """What the AI will be told: the draft compiled with the current profile."""
    emp = await _get_employee(ctx, employee_id)
    profile, _ = await get_profile(ctx)
    compiled = compile_employee(
        EmployeeConfig.model_validate(emp.draft_config), profile, ctx.workspace.name
    )
    return PreviewOut(
        greeting=compiled.greeting,
        system_prompt=compiled.system_prompt,
        tools=compiled.tools_dict(),
    )


@router.post("/w/{slug}/employees/{employee_id}/publish", response_model=EmployeeOut)
async def publish_employee(
    employee_id: uuid.UUID, body: PublishIn, ctx: WorkspaceContext = require_role(Role.editor)
) -> EmployeeOut:
    emp = await _get_employee(ctx, employee_id)
    profile, _ = await get_profile(ctx)
    try:
        config = EmployeeConfig.model_validate(emp.draft_config)
    except ValidationError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    problems = config.validate_for_publish(profile)
    if problems:
        raise HTTPException(status.HTTP_409_CONFLICT, " ".join(problems))
    from vap.api.routers.sims import gate_problems

    if gate := await gate_problems(ctx, emp):
        raise HTTPException(status.HTTP_409_CONFLICT, " ".join(gate))
    compiled = compile_employee(config, profile, ctx.workspace.name)
    last = (
        await ctx.db.execute(
            select(func.max(EmployeeVersion.version)).where(EmployeeVersion.employee_id == emp.id)
        )
    ).scalar_one()
    ver = EmployeeVersion(
        employee_id=emp.id,
        workspace_id=ctx.workspace_id,
        version=(last or 0) + 1,
        config=config.model_dump(mode="json"),
        profile=profile.model_dump(mode="json"),
        compiled_prompt=compiled.system_prompt,
        tools=compiled.tools_dict(),
        notes=body.notes,
        published_by=ctx.user.id,
    )
    ctx.db.add(ver)
    await ctx.db.flush()
    emp.published_version_id = ver.id
    if emp.status == EmployeeStatus.draft:
        emp.status = EmployeeStatus.live
    audit(ctx, "employee.published", "employee", emp.id, name=emp.name, version=ver.version)
    await ctx.db.flush()
    await invalidate_published(ctx.workspace_id, emp.id)
    await ctx.db.refresh(emp)
    return await _detail(ctx, emp)


@router.get("/w/{slug}/employees/{employee_id}/versions", response_model=list[VersionSummary])
async def list_versions(employee_id: uuid.UUID, ctx: WS) -> list[EmployeeVersion]:
    await _get_employee(ctx, employee_id)
    rows = await ctx.db.execute(
        select(EmployeeVersion)
        .where(EmployeeVersion.employee_id == employee_id)
        .order_by(EmployeeVersion.version.desc())
    )
    return list(rows.scalars())


async def _get_version(ctx: WorkspaceContext, employee_id: uuid.UUID, version: int):
    await _get_employee(ctx, employee_id)
    ver = (
        await ctx.db.execute(
            select(EmployeeVersion).where(
                EmployeeVersion.employee_id == employee_id, EmployeeVersion.version == version
            )
        )
    ).scalar_one_or_none()
    if not ver:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Version not found")
    return ver


@router.get("/w/{slug}/employees/{employee_id}/versions/{version}", response_model=VersionOut)
async def get_version(employee_id: uuid.UUID, version: int, ctx: WS) -> EmployeeVersion:
    return await _get_version(ctx, employee_id, version)


@router.post(
    "/w/{slug}/employees/{employee_id}/versions/{version}/restore", response_model=EmployeeOut
)
async def restore_version(
    employee_id: uuid.UUID, version: int, ctx: WorkspaceContext = require_role(Role.editor)
) -> EmployeeOut:
    """Copy an old version's config into the draft (publish it to roll back)."""
    ver = await _get_version(ctx, employee_id, version)
    emp = await _get_employee(ctx, employee_id)
    emp.draft_config = ver.config
    emp.name = ver.config["persona"]["name"]
    audit(ctx, "employee.restored", "employee", emp.id, name=emp.name, version=version)
    await ctx.db.flush()
    await ctx.db.refresh(emp)
    return await _detail(ctx, emp)


@router.post("/w/{slug}/employees/{employee_id}/test-call", response_model=TestCallOut)
async def create_test_call(
    employee_id: uuid.UUID, body: TestCallIn, ctx: WorkspaceContext = require_role(Role.editor)
) -> TestCallOut:
    emp = await _get_employee(ctx, employee_id)
    if body.target == "published" and not emp.published_version_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Not published yet")
    ttl = 120
    token = tokens.sign(
        {
            "kind": "test_call",
            "ws": str(ctx.workspace_id),
            "emp": str(emp.id),
            "target": body.target,
            "user": str(ctx.user.id),
        },
        ttl_s=ttl,
    )
    return TestCallOut(token=token, offer_url="/voice/webrtc/offer", expires_in=ttl)


__all__ = ["SKILL_TYPES", "router"]
