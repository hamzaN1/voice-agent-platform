"""Run one scenario in text mode and score it."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field

from loguru import logger

from vap.scheduling.scheduler import Clock
from vap.sims.agent import AgentLLM, TextAgent
from vap.sims.caller import Caller
from vap.sims.checks import Check, Transcript, evaluate, unbacked
from vap.sims.scenario import Scenario
from vap.voice.bot import system_prompt_for
from vap.voice.recorder import Recorder
from vap.voice.setup import CallSetup, start_conversation
from vap.voice.tools import CallState, ToolRuntime


@dataclass
class SimOutcome:
    conversation_id: uuid.UUID | None
    transcript: Transcript
    checks: list[Check]
    metrics: dict = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)


def percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile (no interpolation: small samples stay honest)."""
    vs = sorted(v for v in values if v is not None)
    if not vs:
        return None
    k = max(0, min(len(vs) - 1, math.ceil(q / 100 * len(vs)) - 1))
    return vs[k]


class _LoggingRuntime(ToolRuntime):
    """Keeps an in-memory copy of every tool call for scoring."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.log: list[dict] = []

    async def call(self, name, args):
        result = await super().call(name, args)
        self.log.append(
            {"name": name, "args": args or {}, "result": result, "ok": "error" not in result}
        )
        return result


async def _discard_side_effects(setup: CallSetup) -> None:
    """A simulated booking mustn't take a real slot, and simulated messages don't
    belong in the inbox. The tool log keeps what happened."""
    from sqlalchemy import delete

    from vap.core.db import tenant_session
    from vap.models import Appointment, Message

    async with tenant_session(workspace_id=setup.workspace_id) as s:
        for model in (Appointment, Message):
            await s.execute(delete(model).where(model.conversation_id == setup.conversation_id))


async def run_text(
    setup: CallSetup,
    scenario: Scenario,
    llm: AgentLLM,
    caller: Caller,
    clock: Clock | None = None,
    meta: dict | None = None,
) -> SimOutcome:
    setup.channel = "simulation"
    await start_conversation(
        setup,
        from_number=scenario.facts.phone,
        meta={"simulation": scenario.name, **(meta or {})},
    )
    assert setup.conversation_id
    clock = clock or Clock(setup.tz)
    state = CallState()
    recorder = Recorder(setup.workspace_id, setup.conversation_id)
    recorder.start()
    runtime = _LoggingRuntime(setup, state, recorder, clock)
    agent = TextAgent(llm, runtime, system_prompt_for(setup, clock), setup.compiled.greeting)
    recorder.update(
        meta={"employee_name": setup.employee_name, "llm": llm.name, "simulation": scenario.name}
    )

    agent_lines = [setup.compiled.greeting]
    caller_lines: list[str] = []
    ttfts: list[float] = []
    recorder.turn({"idx": 0, "bot_text": setup.compiled.greeting})
    said = setup.compiled.greeting
    ended_by: str | None = None
    turns = 0
    error: str | None = None
    try:
        for idx in range(1, scenario.expect.max_turns + 2):
            line = await caller.next(said)
            if line is None:
                ended_by = "caller"
                break
            if idx > scenario.expect.max_turns:
                ended_by = "max_turns"
                break
            turns = idx
            caller_lines.append(line)
            turn = await agent.respond(line)
            said = turn.text
            if turn.text:
                agent_lines.append(turn.text)
            if turn.ttft_ms is not None:
                ttfts.append(turn.ttft_ms)
            recorder.turn(
                {"idx": idx, "user_text": line, "bot_text": turn.text, "llm_ttft_ms": turn.ttft_ms}
            )
            if state.ended_by:
                ended_by = state.ended_by
                break
    except Exception as e:  # a provider error fails this scenario, not the whole run
        logger.exception(f"Simulation {scenario.name!r} failed")
        error = f"{type(e).__name__}: {e}"
        ended_by = "error"
    finally:
        await recorder.finish(
            end_reason={"max_turns": "max_length", "error": "unknown"}.get(ended_by or "", ended_by)
            or "unknown",
            outcome=state.outcome(),
            next_action=state.next_action,
            transfer_target=state.transfer_to,
        )

    await _discard_side_effects(setup)
    t = Transcript(
        agent_lines=agent_lines,
        caller_lines=caller_lines,
        tool_calls=runtime.log,
        outcomes=state.outcomes,
        ended_by=ended_by,
        turns=turns,
    )
    checks = evaluate(scenario, t)
    if error:
        checks.insert(0, Check("Ran without errors", False, error))
    metrics = {
        "turns": turns,
        "ended_by": ended_by,
        "outcome": state.outcome(),
        "response_p50_ms": percentile(ttfts, 50),
        "response_p95_ms": percentile(ttfts, 95),
        "unbacked_promises": unbacked(t),
        "tools": [c["name"] for c in runtime.log],
    }
    return SimOutcome(setup.conversation_id, t, checks, metrics)
