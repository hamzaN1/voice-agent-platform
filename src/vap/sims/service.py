"""Job: run a suite against an employee and store the results."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from statistics import median

from loguru import logger
from sqlalchemy import select

from vap.config import Settings, get_settings
from vap.core.db import tenant_session
from vap.core.jobs import job
from vap.llm import LLMNotConfigured, get_llm
from vap.models import (
    Conversation,
    PhoneEndpoint,
    SimResult,
    SimRun,
    SimScenario,
    ToolCall,
    TranscriptSegment,
)
from vap.sims.agent import AgentLLM, ClaudeAgentLLM
from vap.sims.caller import Caller, LLMCaller, ScriptedCaller
from vap.sims.checks import Transcript
from vap.sims.runner import SimOutcome, percentile, run_text
from vap.sims.scenario import Scenario
from vap.sims.sip import SimUnavailable, caller_voice, run_sip
from vap.voice.providers import DEFAULT_MODELS
from vap.voice.setup import CallSetup, load_draft, load_published


def default_agent(settings: Settings, setup: CallSetup) -> AgentLLM:
    llm = setup.config.llm
    model = (llm.model if llm.provider == "anthropic" else "") or DEFAULT_MODELS["anthropic"]
    return ClaudeAgentLLM(settings, model)


# Tests swap these for fakes.
agent_factory: Callable[[Settings, CallSetup], AgentLLM] = default_agent
voice_factory = caller_voice


def _caller(kind: str, scenario: Scenario) -> Caller:
    if kind == "llm":
        return LLMCaller(scenario, get_llm())
    return ScriptedCaller(scenario)


async def _setup(run: SimRun) -> CallSetup | None:
    if run.target == "published":
        return await load_published(run.workspace_id, run.employee_id)
    return await load_draft(run.workspace_id, run.employee_id)


async def _transcript_for(ws: uuid.UUID, number: str) -> tuple[uuid.UUID | None, Transcript]:
    """The conversation a SIP simulation produced, found by its unique caller ID."""
    import asyncio

    conv = None
    for _ in range(60):  # the runtime finishes writing shortly after hangup
        async with tenant_session(workspace_id=ws) as s:
            conv = (
                await s.execute(
                    select(Conversation)
                    .where(Conversation.from_number.contains(number))
                    .order_by(Conversation.started_at.desc())
                )
            ).scalar_one_or_none()
            if conv and conv.ended_at:
                segs = (
                    await s.execute(
                        select(TranscriptSegment)
                        .where(TranscriptSegment.conversation_id == conv.id)
                        .order_by(TranscriptSegment.at)
                    )
                ).scalars()
                tools = (
                    await s.execute(select(ToolCall).where(ToolCall.conversation_id == conv.id))
                ).scalars()
                segs = list(segs)
                return conv.id, Transcript(
                    agent_lines=[x.text for x in segs if x.role == "assistant"],
                    caller_lines=[x.text for x in segs if x.role == "user"],
                    tool_calls=[{"name": t.name, "args": t.args, "ok": t.ok} for t in tools],
                    outcomes=[conv.outcome or "answered"],
                    ended_by=conv.end_reason,
                    turns=0,
                )
        await asyncio.sleep(0.5)
    return (conv.id if conv else None), Transcript([], [], [], [], None, 0)


async def _place_call_factory():
    from vap.telephony.loopback import SimCallServer

    server = SimCallServer(get_settings(), port=0)
    await server.__aenter__()
    return server


async def _run_one(run: SimRun, sc: SimScenario, settings: Settings) -> SimOutcome:
    scenario = Scenario.model_validate(sc.spec)
    setup = await _setup(run)
    if setup is None:
        raise SimUnavailable(
            "The employee isn't live." if run.target == "published" else "Employee not found."
        )
    caller = _caller(run.caller, scenario)
    if run.mode == "text":
        llm = agent_factory(settings, setup)
        return await run_text(setup, scenario, llm, caller, meta={"sim_run": str(run.id)})

    async with tenant_session(workspace_id=run.workspace_id) as s:
        ext = (
            await s.execute(
                select(PhoneEndpoint.value).where(
                    PhoneEndpoint.employee_id == run.employee_id, PhoneEndpoint.kind == "extension"
                )
            )
        ).scalar_one_or_none()
    if not ext:
        raise SimUnavailable("The employee has no extension to call.")
    server = await _place_call_factory()
    try:
        return await run_sip(
            extension=ext,
            scenario=scenario,
            caller=caller,
            voice=voice_factory(settings),
            place_call=lambda e, cid: server.place_call(e, caller_id=cid),
            load_transcript=lambda n: _transcript_for(run.workspace_id, n),
        )
    finally:
        await server.__aexit__(None, None, None)


def summarize(outcomes: list[SimOutcome], mode: str) -> dict:
    n = len(outcomes)
    passed = sum(1 for o in outcomes if o.passed)
    s: dict = {
        "total": n,
        "passed": passed,
        "pass_rate": round(passed / n, 3) if n else None,
        "unbacked_promises": sum(o.metrics.get("unbacked_promises", 0) for o in outcomes),
    }
    if mode == "text":
        p50s = [o.metrics["response_p50_ms"] for o in outcomes if o.metrics.get("response_p50_ms")]
        s["response_p50_ms"] = round(median(p50s)) if p50s else None
    else:
        all_ttfa = [x for o in outcomes for x in o.metrics.get("ttfa_ms", [])]
        s["ttfa_p50_ms"] = percentile(all_ttfa, 50)
        s["ttfa_p95_ms"] = percentile(all_ttfa, 95)
        barge = [o.metrics["barge_in_ms"] for o in outcomes if o.metrics.get("barge_in_ms")]
        s["barge_in_ms"] = round(median(barge)) if barge else None
    return s


@job
async def run_simulation(workspace_id: str, run_id: str) -> None:
    ws, rid = uuid.UUID(str(workspace_id)), uuid.UUID(str(run_id))
    settings = get_settings()
    async with tenant_session(workspace_id=ws) as s:
        run = await s.get(SimRun, rid)
        if not run:
            return
        run.status = "running"
        scenarios = list(
            (
                await s.execute(
                    select(SimScenario)
                    .where(SimScenario.suite_id == run.suite_id)
                    .order_by(SimScenario.position)
                )
            ).scalars()
        )
    outcomes: list[SimOutcome] = []
    error: str | None = None
    try:
        for sc in scenarios:
            out = await _run_one(run, sc, settings)
            outcomes.append(out)
            async with tenant_session(workspace_id=ws) as s:
                s.add(
                    SimResult(
                        workspace_id=ws,
                        run_id=rid,
                        scenario_id=sc.id,
                        scenario_name=sc.spec.get("name", "Scenario"),
                        conversation_id=out.conversation_id,
                        passed=out.passed,
                        checks=[c.to_dict() for c in out.checks],
                        metrics=out.metrics,
                    )
                )
                r = await s.get(SimRun, rid)
                r.summary = {**summarize(outcomes, run.mode), "done": len(outcomes)}
    except LLMNotConfigured:
        error = (
            "Simulations need ANTHROPIC_API_KEY: the employee (in text mode) and the "
            "simulated caller run on Claude."
        )
    except SimUnavailable as e:
        error = str(e)
    except Exception as e:
        logger.exception(f"Simulation run {rid} failed")
        error = f"{type(e).__name__}: {e}"
    async with tenant_session(workspace_id=ws) as s:
        r = await s.get(SimRun, rid)
        r.status = "failed" if error else "done"
        r.error = error
        r.finished_at = datetime.now(UTC)
        r.summary = {
            **summarize(outcomes, run.mode),
            "done": len(outcomes),
            "scenarios": len(scenarios),
        }
    logger.info(f"Simulation run {rid}: {r.status} {r.summary}")
