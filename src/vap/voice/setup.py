"""Everything a call needs before audio starts: who answers, with which config.

Routing (extension -> workspace + employee) is the only cross-tenant step and
runs as the schema owner. Everything after it runs in a tenant session for
that workspace, under row-level security.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from loguru import logger
from sqlalchemy import select

from vap.core.cache import get_redis
from vap.core.db import system_session, tenant_session
from vap.employees.compiler import CompiledEmployee, ToolSpec, compile_employee
from vap.employees.config import EmployeeConfig
from vap.employees.profile import BusinessProfile
from vap.models import (
    BusinessProfileRow,
    Contact,
    Conversation,
    Employee,
    EmployeeStatus,
    EmployeeVersion,
    PhoneEndpoint,
    SipTrunk,
    Workspace,
)
from vap.scheduling.scheduler import digits


@dataclass
class CallSetup:
    workspace_id: uuid.UUID
    workspace_name: str
    timezone: str
    employee_id: uuid.UUID
    employee_name: str
    version_id: uuid.UUID | None  # None = unpublished draft (browser test call)
    version: int | None
    config: EmployeeConfig
    profile: BusinessProfile
    compiled: CompiledEmployee
    channel: str  # phone | webcall | simulation
    conversation_id: uuid.UUID | None = None
    caller_number: str | None = None
    contact_id: uuid.UUID | None = None
    contact_name: str | None = None
    meta: dict = field(default_factory=dict)
    # Workspace settings read at call start (not cached, so changes apply at once).
    record: bool = False
    announce_recording: bool = False
    # PJSIP endpoint of the workspace's own trunk, for transfers to outside numbers.
    trunk_endpoint: str | None = None

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def keyterms(self) -> list[str]:
        terms = [self.workspace_name, self.config.persona.name]
        terms += [s.name for s in self.profile.services]
        transfer = self.config.skill("transfer")
        if transfer:
            terms += [t.label for t in transfer.targets]
        return list(dict.fromkeys(t for t in terms if t))


def published_cache_key(workspace_id: uuid.UUID | str, employee_id: uuid.UUID | str) -> str:
    return f"ws:{workspace_id}:employee:{employee_id}:published"


async def invalidate_published(workspace_id: uuid.UUID, employee_id: uuid.UUID) -> None:
    await get_redis().delete(published_cache_key(workspace_id, employee_id))


def trunk_endpoint_name(workspace_id: uuid.UUID) -> str:
    return f"trunk-{workspace_id.hex[:12]}"


async def route_extension(value: str, trunk: str = "") -> tuple[uuid.UUID, uuid.UUID] | None:
    """Cross-tenant: which workspace and employee answer this number?

    ``trunk`` is the PJSIP endpoint a call arrived on (``VAP_TRUNK``). A
    workspace's trunk only reaches that workspace's numbers, so one customer's
    carrier can't ring another customer's employees. Calls with no workspace
    trunk (internal phones, the platform trunk) route by number alone.
    """
    value = value.strip().lstrip("+")
    async with system_session() as s:
        rows = list(
            (
                await s.execute(
                    select(PhoneEndpoint.workspace_id, PhoneEndpoint.employee_id).where(
                        PhoneEndpoint.value == value
                    )
                )
            ).all()
        )
        if not rows and trunk.startswith("trunk-") and len(value) >= 7:
            # Carriers differ on country codes: match a DID on its last 10 digits,
            # within the trunk's own workspace only.
            rows = [
                r
                for r in (
                    await s.execute(
                        select(
                            PhoneEndpoint.workspace_id,
                            PhoneEndpoint.employee_id,
                            PhoneEndpoint.value,
                        ).where(PhoneEndpoint.kind == "did")
                    )
                ).all()
                if r.value[-10:] == value[-10:] and trunk_endpoint_name(r.workspace_id) == trunk
            ]
    row = rows[0] if rows else None
    if not row or not row.employee_id:
        return None
    if trunk.startswith("trunk-") and trunk_endpoint_name(row.workspace_id) != trunk:
        logger.warning(f"Call on {trunk} for {value}, which belongs to another workspace")
        return None
    return row.workspace_id, row.employee_id


async def load_published(workspace_id: uuid.UUID, employee_id: uuid.UUID) -> CallSetup | None:
    """The live version of an employee, or None if it isn't live. Cached in Dragonfly."""
    r = get_redis()
    key = published_cache_key(workspace_id, employee_id)
    cached = await r.get(key)
    if cached:
        data = json.loads(cached)
    else:
        async with tenant_session(workspace_id=workspace_id) as s:
            row = (
                await s.execute(
                    select(Employee, EmployeeVersion, Workspace)
                    .join(EmployeeVersion, EmployeeVersion.id == Employee.published_version_id)
                    .join(Workspace, Workspace.id == Employee.workspace_id)
                    .where(Employee.id == employee_id)
                )
            ).first()
            if not row:
                return None
            emp, ver, ws = row
            data = {
                "status": emp.status.value,
                "workspace_name": ws.name,
                "timezone": ws.timezone,
                "employee_name": emp.name,
                "version_id": str(ver.id),
                "version": ver.version,
                "config": ver.config,
                "profile": ver.profile,
                "system_prompt": ver.compiled_prompt,
                "tools": ver.tools,
            }
        await r.set(key, json.dumps(data), ex=3600)
    if data["status"] != EmployeeStatus.live.value:
        return None
    config = EmployeeConfig.model_validate(data["config"])
    from vap.employees.compiler import render_greeting

    return CallSetup(
        workspace_id=workspace_id,
        workspace_name=data["workspace_name"],
        timezone=data["timezone"],
        employee_id=employee_id,
        employee_name=data["employee_name"],
        version_id=uuid.UUID(data["version_id"]),
        version=data["version"],
        config=config,
        profile=BusinessProfile.model_validate(data["profile"]),
        compiled=CompiledEmployee(
            system_prompt=data["system_prompt"],
            greeting=render_greeting(config, data["workspace_name"]),
            tools=[ToolSpec(**t) for t in data["tools"]],
        ),
        channel="phone",
    )


async def load_draft(workspace_id: uuid.UUID, employee_id: uuid.UUID) -> CallSetup | None:
    """The current draft, compiled against the current business profile (test calls)."""
    async with tenant_session(workspace_id=workspace_id) as s:
        row = (
            await s.execute(
                select(Employee, Workspace)
                .join(Workspace, Workspace.id == Employee.workspace_id)
                .where(Employee.id == employee_id)
            )
        ).first()
        if not row:
            return None
        emp, ws = row
        prof_row = await s.get(BusinessProfileRow, workspace_id)
    profile = BusinessProfile.model_validate(prof_row.profile if prof_row else {})
    config = EmployeeConfig.model_validate(emp.draft_config)
    return CallSetup(
        workspace_id=workspace_id,
        workspace_name=ws.name,
        timezone=ws.timezone,
        employee_id=employee_id,
        employee_name=emp.name,
        version_id=None,
        version=None,
        config=config,
        profile=profile,
        compiled=compile_employee(config, profile, ws.name),
        channel="webcall",
    )


async def start_conversation(
    setup: CallSetup,
    *,
    from_number: str | None = None,
    to_number: str | None = None,
    asterisk_uniqueid: str | None = None,
    meta: dict | None = None,
) -> CallSetup:
    """Create the conversation row and recognize the caller (contacts)."""
    async with tenant_session(workspace_id=setup.workspace_id) as s:
        num = digits(from_number or "")
        if setup.channel == "phone" and len(num) >= 7:
            contact = (
                await s.execute(
                    select(Contact).where(
                        Contact.workspace_id == setup.workspace_id, Contact.phone == num
                    )
                )
            ).scalar_one_or_none()
            if contact:
                contact.last_seen_at = datetime.now(UTC)
            else:
                contact = Contact(workspace_id=setup.workspace_id, phone=num)
                s.add(contact)
                await s.flush()
            setup.contact_id, setup.contact_name = contact.id, contact.name
        ws_settings = (
            await s.execute(select(Workspace.settings).where(Workspace.id == setup.workspace_id))
        ).scalar_one_or_none() or {}
        if setup.channel == "phone":
            setup.trunk_endpoint = (
                await s.execute(
                    select(SipTrunk.workspace_id).where(
                        SipTrunk.workspace_id == setup.workspace_id, SipTrunk.active
                    )
                )
            ).scalar_one_or_none() and trunk_endpoint_name(setup.workspace_id)
        rec = ws_settings.get("recording") or {}
        setup.record = bool(rec.get("enabled")) and setup.channel != "simulation"
        setup.announce_recording = setup.record and bool(rec.get("announce", True))
        conv = Conversation(
            workspace_id=setup.workspace_id,
            employee_id=setup.employee_id,
            employee_version_id=setup.version_id,
            channel=setup.channel,
            from_number=from_number,
            to_number=to_number,
            contact_id=setup.contact_id,
            asterisk_uniqueid=asterisk_uniqueid,
            meta={**(meta or {}), "employee_name": setup.employee_name},
        )
        s.add(conv)
        await s.flush()
        setup.conversation_id = conv.id
        setup.caller_number = from_number
    logger.info(
        f"Conversation {setup.conversation_id}: {setup.channel} to {setup.employee_name} "
        f"(v{setup.version or 'draft'}) in {setup.workspace_name}"
    )
    return setup
