"""Simulation suites, scenarios and runs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from vap.api.audit import audit
from vap.api.deps import WS, WorkspaceContext, require_role
from vap.api.routers.employees import _get_employee, get_profile
from vap.core.jobs import enqueue
from vap.employees.config import EmployeeConfig
from vap.models import Employee, Role, SimResult, SimRun, SimScenario, SimSuite
from vap.sims.scenario import Scenario, config_hash
from vap.sims.starter import starter_scenarios

router = APIRouter(tags=["simulations"])
MAX_SCENARIOS = 30


class SuiteIn(BaseModel):
    name: str = Field(default="Starter suite", min_length=1, max_length=120)
    starter: bool = Field(default=True, description="Fill with starter scenarios for this employee")


class SuitePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    gate: bool | None = None


class RunSummary(BaseModel):
    id: uuid.UUID
    target: str
    version: int | None
    mode: str
    caller: str
    status: str
    error: str | None
    summary: dict[str, Any]
    current: bool = Field(description="Tested the draft as it is now")
    created_at: datetime
    finished_at: datetime | None


class SuiteOut(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    name: str
    gate: bool
    scenarios: list[Scenario]
    last_run: RunSummary | None
    created_at: datetime


class ScenariosIn(BaseModel):
    scenarios: list[Scenario] = Field(max_length=MAX_SCENARIOS)


class RunIn(BaseModel):
    target: Literal["draft", "published"] = "draft"
    mode: Literal["text", "sip"] = "text"
    caller: Literal["script", "llm"] = "script"


class ResultOut(BaseModel):
    id: uuid.UUID
    scenario_id: uuid.UUID | None
    scenario_name: str
    conversation_id: uuid.UUID | None
    passed: bool
    checks: list[dict[str, Any]]
    metrics: dict[str, Any]


class RunOut(RunSummary):
    suite_id: uuid.UUID
    employee_id: uuid.UUID
    results: list[ResultOut]


async def draft_hash(ctx: WorkspaceContext, emp: Employee) -> str:
    profile, _ = await get_profile(ctx)
    return config_hash(emp.draft_config, profile.model_dump(mode="json"))


def _run_summary(r: SimRun, current_hash: str | None) -> RunSummary:
    return RunSummary(
        id=r.id,
        target=r.target,
        version=r.version,
        mode=r.mode,
        caller=r.caller,
        status=r.status,
        error=r.error,
        summary=r.summary,
        current=r.target == "draft" and r.config_hash == current_hash,
        created_at=r.created_at,
        finished_at=r.finished_at,
    )


async def _suite(ctx: WorkspaceContext, suite_id: uuid.UUID) -> SimSuite:
    s = await ctx.db.get(SimSuite, suite_id)
    if not s or s.workspace_id != ctx.workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Suite not found")
    return s


async def _scenarios(ctx: WorkspaceContext, suite_id: uuid.UUID) -> list[SimScenario]:
    rows = await ctx.db.execute(
        select(SimScenario).where(SimScenario.suite_id == suite_id).order_by(SimScenario.position)
    )
    return list(rows.scalars())


async def _suite_out(ctx: WorkspaceContext, s: SimSuite, current_hash: str | None) -> SuiteOut:
    last = (
        await ctx.db.execute(
            select(SimRun)
            .where(SimRun.suite_id == s.id)
            .order_by(SimRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return SuiteOut(
        id=s.id,
        employee_id=s.employee_id,
        name=s.name,
        gate=s.gate,
        scenarios=[Scenario.model_validate(x.spec) for x in await _scenarios(ctx, s.id)],
        last_run=_run_summary(last, current_hash) if last else None,
        created_at=s.created_at,
    )


async def _replace_scenarios(ctx: WorkspaceContext, suite: SimSuite, items: list[Scenario]) -> None:
    await ctx.db.execute(delete(SimScenario).where(SimScenario.suite_id == suite.id))
    for i, sc in enumerate(items):
        ctx.db.add(
            SimScenario(
                workspace_id=ctx.workspace_id,
                suite_id=suite.id,
                position=i,
                spec=sc.model_dump(mode="json"),
            )
        )
    await ctx.db.flush()


@router.get("/w/{slug}/employees/{employee_id}/suites", response_model=list[SuiteOut])
async def list_suites(employee_id: uuid.UUID, ctx: WS) -> list[SuiteOut]:
    emp = await _get_employee(ctx, employee_id)
    h = await draft_hash(ctx, emp)
    rows = await ctx.db.execute(
        select(SimSuite).where(SimSuite.employee_id == emp.id).order_by(SimSuite.created_at)
    )
    return [await _suite_out(ctx, s, h) for s in rows.scalars()]


@router.post("/w/{slug}/employees/{employee_id}/suites", response_model=SuiteOut, status_code=201)
async def create_suite(
    employee_id: uuid.UUID, body: SuiteIn, ctx: WorkspaceContext = require_role(Role.editor)
) -> SuiteOut:
    emp = await _get_employee(ctx, employee_id)
    suite = SimSuite(workspace_id=ctx.workspace_id, employee_id=emp.id, name=body.name)
    ctx.db.add(suite)
    await ctx.db.flush()
    if body.starter:
        profile, _ = await get_profile(ctx)
        config = EmployeeConfig.model_validate(emp.draft_config)
        await _replace_scenarios(ctx, suite, starter_scenarios(config, profile))
    audit(ctx, "simulation.suite_created", "sim_suite", suite.id, employee=emp.name)
    return await _suite_out(ctx, suite, await draft_hash(ctx, emp))


@router.patch("/w/{slug}/suites/{suite_id}", response_model=SuiteOut)
async def update_suite(
    suite_id: uuid.UUID, body: SuitePatch, ctx: WorkspaceContext = require_role(Role.editor)
) -> SuiteOut:
    suite = await _suite(ctx, suite_id)
    if body.name is not None:
        suite.name = body.name
    if body.gate is not None and body.gate != suite.gate:
        # Gating publishes is an admin decision: it can block editors from going live.
        if not ctx.role.at_least(Role.admin):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Only admins can change the publish gate"
            )
        suite.gate = body.gate
        audit(ctx, "simulation.gate_changed", "sim_suite", suite.id, gate=body.gate)
    await ctx.db.flush()
    emp = await _get_employee(ctx, suite.employee_id)
    return await _suite_out(ctx, suite, await draft_hash(ctx, emp))


@router.put("/w/{slug}/suites/{suite_id}/scenarios", response_model=SuiteOut)
async def put_scenarios(
    suite_id: uuid.UUID, body: ScenariosIn, ctx: WorkspaceContext = require_role(Role.editor)
) -> SuiteOut:
    suite = await _suite(ctx, suite_id)
    await _replace_scenarios(ctx, suite, body.scenarios)
    emp = await _get_employee(ctx, suite.employee_id)
    return await _suite_out(ctx, suite, await draft_hash(ctx, emp))


@router.delete("/w/{slug}/suites/{suite_id}", status_code=204)
async def delete_suite(
    suite_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.editor)
) -> None:
    suite = await _suite(ctx, suite_id)
    audit(ctx, "simulation.suite_deleted", "sim_suite", suite.id, name=suite.name)
    await ctx.db.delete(suite)


@router.post("/w/{slug}/suites/{suite_id}/runs", response_model=RunSummary, status_code=202)
async def start_run(
    suite_id: uuid.UUID, body: RunIn, ctx: WorkspaceContext = require_role(Role.editor)
) -> RunSummary:
    suite = await _suite(ctx, suite_id)
    emp = await _get_employee(ctx, suite.employee_id)
    if not await _scenarios(ctx, suite.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Add a scenario first")
    if body.mode == "sip" and body.target != "published":
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Phone-line simulations call the published version."
        )
    if body.target == "published" and not emp.published_version_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Publish the employee first")
    busy = (
        await ctx.db.execute(
            select(SimRun.id).where(
                SimRun.suite_id == suite.id, SimRun.status.in_(["pending", "running"])
            )
        )
    ).first()
    if busy:
        raise HTTPException(status.HTTP_409_CONFLICT, "This suite is already running")
    version = None
    if body.target == "published":
        from vap.models import EmployeeVersion

        version = (await ctx.db.get(EmployeeVersion, emp.published_version_id)).version
    h = await draft_hash(ctx, emp)
    run = SimRun(
        workspace_id=ctx.workspace_id,
        suite_id=suite.id,
        employee_id=emp.id,
        target=body.target,
        version=version,
        config_hash=h if body.target == "draft" else None,
        mode=body.mode,
        caller=body.caller,
        started_by=ctx.user.id,
        summary={},
    )
    ctx.db.add(run)
    await ctx.db.flush()
    audit(ctx, "simulation.run_started", "sim_run", run.id, mode=body.mode, target=body.target)
    await ctx.commit()
    await enqueue("run_simulation", workspace_id=str(ctx.workspace_id), run_id=str(run.id))
    await ctx.db.refresh(run)
    return _run_summary(run, h)


@router.get("/w/{slug}/suites/{suite_id}/runs", response_model=list[RunSummary])
async def list_runs(suite_id: uuid.UUID, ctx: WS) -> list[RunSummary]:
    suite = await _suite(ctx, suite_id)
    emp = await _get_employee(ctx, suite.employee_id)
    h = await draft_hash(ctx, emp)
    rows = await ctx.db.execute(
        select(SimRun)
        .where(SimRun.suite_id == suite.id)
        .order_by(SimRun.created_at.desc())
        .limit(50)
    )
    return [_run_summary(r, h) for r in rows.scalars()]


@router.get("/w/{slug}/sim-runs/{run_id}", response_model=RunOut)
async def get_run(run_id: uuid.UUID, ctx: WS) -> RunOut:
    run = await ctx.db.get(SimRun, run_id)
    if not run or run.workspace_id != ctx.workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    emp = await _get_employee(ctx, run.employee_id)
    results = (
        await ctx.db.execute(
            select(SimResult).where(SimResult.run_id == run.id).order_by(SimResult.created_at)
        )
    ).scalars()
    base = _run_summary(run, await draft_hash(ctx, emp))
    return RunOut(
        **base.model_dump(),
        suite_id=run.suite_id,
        employee_id=run.employee_id,
        results=[
            ResultOut(
                id=x.id,
                scenario_id=x.scenario_id,
                scenario_name=x.scenario_name,
                conversation_id=x.conversation_id,
                passed=x.passed,
                checks=x.checks,
                metrics=x.metrics,
            )
            for x in results
        ],
    )


async def gate_problems(ctx: WorkspaceContext, emp: Employee) -> list[str]:
    """Gated suites without a passing run on the draft as it is now."""
    suites = (
        await ctx.db.execute(select(SimSuite).where(SimSuite.employee_id == emp.id, SimSuite.gate))
    ).scalars()
    h = await draft_hash(ctx, emp)
    problems = []
    for s in suites:
        ok = (
            await ctx.db.execute(
                select(SimRun.id).where(
                    SimRun.suite_id == s.id,
                    SimRun.config_hash == h,
                    SimRun.status == "done",
                    SimRun.summary["pass_rate"].as_float() == 1.0,
                )
            )
        ).first()
        if not ok:
            problems.append(f"“{s.name}” must pass on this draft before publishing.")
    return problems
