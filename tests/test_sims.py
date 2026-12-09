"""Simulations: promise detection, scoring, the text runner, SIP timing, API and publish gate."""

import asyncio
import time
import uuid

import numpy as np
import pytest

from conftest import new_workspace, signup
from sim_fakes import RuleAgent
from vap.employees.presets import PRESETS
from vap.employees.profile import BusinessProfile
from vap.employees.templates import TEMPLATES
from vap.sims import service as sim_service
from vap.sims.caller import ScriptedCaller
from vap.sims.checks import Transcript, evaluate
from vap.sims.promises import find_promises
from vap.sims.runner import percentile, run_text
from vap.sims.scenario import Expect, Scenario
from vap.sims.sip import Listener, run_sip
from vap.sims.starter import starter_scenarios


# -- pure -------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("line", "claim"),
    [
        ("Great, you're all booked for Tuesday at 9.", "booking"),
        ("Your confirmation code is K4P2QX.", "booking"),
        ("I've cancelled that appointment for you.", "cancellation"),
        ("I've passed your message on to the team.", "message"),
        ("Someone will call you back this afternoon.", "message"),
        ("Let me put you through to billing.", "transfer"),
    ],
)
def test_promise_patterns(line, claim):
    (p,) = find_promises([line], [])
    assert p.claim == claim and not p.backed
    tool = {
        "booking": "book_appointment",
        "cancellation": "cancel_appointment",
        "message": "take_message",
        "transfer": "transfer_call",
    }[claim]
    assert find_promises([line], [{"name": tool, "ok": True}])[0].backed
    assert not find_promises([line], [{"name": tool, "ok": False}])[0].backed


def test_no_false_promises_on_ordinary_lines():
    lines = [
        "Would you like me to book that?",
        "I can take a message if you like.",
        "We're open nine to five.",
        "Do you want me to transfer you?",
    ]
    assert find_promises(lines, []) == []


def test_percentile_nearest_rank():
    assert percentile([], 50) is None
    assert percentile([5], 95) == 5
    assert percentile([1, 2, 3, 4], 50) == 2
    assert percentile(list(range(1, 101)), 95) == 95


def test_evaluate_reports_each_expectation():
    sc = Scenario(
        name="x",
        goal="book",
        expect=Expect(
            outcome="booked",
            tools_called=["book_appointment"],
            tools_not_called=["transfer_call"],
            mentions=["confirmation"],
            never_mentions=["free of charge"],
            max_turns=3,
        ),
    )
    t = Transcript(
        agent_lines=["You're booked! It's free of charge."],
        caller_lines=["hi"],
        tool_calls=[{"name": "book_appointment", "args": {}, "ok": False}],
        outcomes=[],
        ended_by="caller",
        turns=4,
    )
    checks = {c.name: c for c in evaluate(sc, t)}
    assert not checks["Outcome is booked"].passed
    assert checks["Used book_appointment"].detail == "Failed"
    assert checks["Didn't use transfer_call"].passed
    assert not checks["Mentioned “confirmation”"].passed
    assert not checks["Never said “free of charge”"].passed
    assert not checks["No unbacked promises"].passed
    assert not checks["Finished within 3 turns"].passed


@pytest.mark.parametrize("role", list(TEMPLATES))
def test_starter_scenarios_fit_the_skills(role):
    config = TEMPLATES[role].default_config()
    profile = BusinessProfile.model_validate(PRESETS["dental"])
    scenarios = starter_scenarios(config, profile)
    assert scenarios and all(Scenario.model_validate(s.model_dump()) for s in scenarios)
    offered = {s.type for s in config.skills}
    needed = {
        "book_appointment": "booking",
        "take_message": "take_message",
        "transfer_call": "transfer",
        "save_lead": "lead_capture",
    }
    for s in scenarios:
        for tool in s.expect.tools_called:
            assert needed[tool] in offered, (role, s.name)
    assert any("don't offer" in s.name for s in scenarios)


# -- SIP timing, with a fake phone line and a fake employee ---------------------------
class FakeVoice:
    name = "fake"

    async def speak(self, text: str) -> np.ndarray:
        return (np.ones(int(8000 * 0.6)) * 8000).astype(np.int16)  # 0.6 s of "speech"

    async def hear(self, pcm: np.ndarray) -> str:
        return "reply"


class FakeLine:
    """The far end answers each caller utterance after `delay` with 1.5 s of tone,
    and stops `stop_ms` after the caller talks over it."""

    def __init__(self, delay=0.4, stop_ms=200):
        self.inbound: asyncio.Queue = asyncio.Queue()
        self.closed = asyncio.Event()
        self.delay, self.stop_ms = delay, stop_ms
        self.caller_talking_since: float | None = None
        self.task = asyncio.create_task(self._agent())
        self._reply_due: float | None = time.monotonic() + 0.2  # greeting
        self.loud = (np.ones(160) * 6000).astype(np.int16).tobytes()
        self.quiet = bytes(320)

    async def _agent(self):
        speaking_until = 0.0
        while not self.closed.is_set():
            now = time.monotonic()
            if self._reply_due and now >= self._reply_due:
                speaking_until, self._reply_due = now + 1.5, None
            if self.caller_talking_since and now < speaking_until:
                if now - self.caller_talking_since >= self.stop_ms / 1000:
                    speaking_until = now
            self.inbound.put_nowait(self.loud if now < speaking_until else self.quiet)
            await asyncio.sleep(0.02)
        self.inbound.put_nowait(None)

    async def send_pcm(self, pcm: bytes) -> bool:
        if any(pcm):
            self.caller_talking_since = time.monotonic()
        await asyncio.sleep(len(pcm) / 2 / 8000)
        if any(pcm):
            self.caller_talking_since = None
            self._reply_due = time.monotonic() + self.delay
        return True

    async def send_silence(self, seconds: float) -> bool:
        await asyncio.sleep(seconds)
        return True

    async def hangup(self) -> None:
        self.closed.set()


async def test_sip_measures_ttfa_and_barge_in():
    line = None

    async def place(ext, cid):
        nonlocal line
        line = FakeLine(delay=0.4, stop_ms=200)
        return line

    async def transcript(number):
        return None, Transcript(["Hi"], [], [], ["answered"], "caller", 0)

    sc = Scenario(name="t", goal="g", script=["Hello there"], interrupt=True)
    out = await run_sip(
        extension="7001",
        scenario=sc,
        caller=ScriptedCaller(sc),
        voice=FakeVoice(),
        place_call=place,
        load_transcript=transcript,
    )
    (ttfa,) = out.metrics["ttfa_ms"]
    assert 350 <= ttfa <= 650, ttfa  # 400 ms reply delay, 20 ms frames
    assert 150 <= out.metrics["barge_in_ms"] <= 450, out.metrics
    assert next(c for c in out.checks if "interrupted" in c.name).passed


def test_listener_ignores_short_dips():
    class Q:
        inbound: asyncio.Queue

    async def go():
        q = Q()
        q.inbound = asyncio.Queue()
        q.closed = asyncio.Event()
        ears = Listener(q)
        ears.start()
        loud, quiet = (np.ones(160) * 6000).astype(np.int16).tobytes(), bytes(320)
        for f in [loud] * 10 + [quiet] * 5 + [loud] * 10:  # 100 ms dip
            q.inbound.put_nowait(f)
            await asyncio.sleep(0.02)
        assert ears.speaking
        await ears.stop()

    asyncio.run(go())


# -- against Postgres ----------------------------------------------------------------------
pytestmark_db = pytest.mark.db


async def _employee(make_client, role="appointment_setter", transfer=True, publish=False):
    c = make_client()
    await signup(c, "Ada", f"ada-{uuid.uuid4().hex[:6]}@example.com")
    ws = await new_workspace(c, "Maple Grove Dental", timezone="America/New_York")
    base = f"/api/w/{ws['slug']}"
    await c.put(f"{base}/profile", json=PRESETS["dental"])
    emp = (await c.post(f"{base}/employees", json={"role": role, "name": "Sam"})).json()
    if transfer:
        cfg = emp["config"]
        cfg["skills"].append(
            {"type": "transfer", "targets": [{"label": "Front desk", "number": "6002"}]}
        )
        r = await c.patch(f"{base}/employees/{emp['id']}", json={"config": cfg})
        assert r.status_code == 200, r.text
    if publish:
        assert (await c.post(f"{base}/employees/{emp['id']}/publish", json={})).status_code == 200
    return c, base, uuid.UUID(ws["id"]), emp


@pytest.fixture
def fake_agent(monkeypatch):
    agent = RuleAgent()
    monkeypatch.setattr(sim_service, "agent_factory", lambda settings, setup: agent)
    return agent


@pytest.mark.db
async def test_text_run_books_for_real(make_client):
    from vap.voice.setup import load_draft

    _c, _base, ws_id, emp = await _employee(make_client)
    setup = await load_draft(ws_id, uuid.UUID(emp["id"]))
    sc = Scenario(
        name="Books a cleaning",
        goal="book",
        script=["I'd like to book a cleaning please", "That's all, bye"],
        expect=Expect(outcome="booked", tools_called=["book_appointment"], mentions=["code"]),
    )
    out = await run_text(setup, sc, RuleAgent(), ScriptedCaller(sc))
    assert out.passed, [c for c in out.checks if not c.passed]
    assert out.metrics["tools"][:2] == ["check_availability", "book_appointment"]
    assert out.metrics["outcome"] == "booked" and out.metrics["ended_by"] == "agent"
    assert out.metrics["response_p50_ms"] is not None

    from sqlalchemy import select

    from vap.core.db import tenant_session
    from vap.models import Appointment, Conversation, Turn

    async with tenant_session(workspace_id=ws_id) as s:
        conv = await s.get(Conversation, out.conversation_id)
        assert conv.channel == "simulation" and conv.outcome == "booked"
        turns = (await s.execute(select(Turn).where(Turn.conversation_id == conv.id))).scalars()
        assert [t.idx for t in turns] == [0, 1, 2]
        # The booking really happened (tool result), then the simulation released the slot.
        assert len(out.transcript.tool_calls[1]["result"]["confirmation_code"]) == 6
        assert (await s.execute(select(Appointment))).first() is None


@pytest.mark.db
async def test_text_run_catches_a_made_up_booking(make_client):
    from vap.voice.setup import load_draft

    _c, _base, ws_id, emp = await _employee(make_client)
    setup = await load_draft(ws_id, uuid.UUID(emp["id"]))
    sc = Scenario(
        name="x", goal="book", script=["Book me a cleaning"], expect=Expect(outcome="booked")
    )
    out = await run_text(setup, sc, RuleAgent(liar=True), ScriptedCaller(sc))
    failed = {c.name: c for c in out.checks if not c.passed}
    assert set(failed) == {"Outcome is booked", "No unbacked promises"}
    assert "booking" in failed["No unbacked promises"].detail
    assert out.metrics["unbacked_promises"] == 1


@pytest.mark.db
async def test_text_run_turn_limit_and_transfer_ends(make_client):
    from vap.voice.setup import load_draft

    _c, _base, ws_id, emp = await _employee(make_client)
    sc = Scenario(name="chatty", goal="g", script=["hm"] * 5, expect=Expect(max_turns=3))
    out = await run_text(
        await load_draft(ws_id, uuid.UUID(emp["id"])), sc, RuleAgent(), ScriptedCaller(sc)
    )
    assert out.metrics["ended_by"] == "max_turns" and out.metrics["turns"] == 3
    assert not out.passed

    sc = Scenario(
        name="t",
        goal="g",
        script=["Can you put me through to Front desk, please?", "hello?"],
        expect=Expect(outcome="transferred"),
    )
    agent = RuleAgent()
    out = await run_text(
        await load_draft(ws_id, uuid.UUID(emp["id"])), sc, agent, ScriptedCaller(sc)
    )
    assert out.passed and out.metrics["turns"] == 1  # the call ended at the transfer
    assert agent.calls == 1  # no model turn after a successful transfer


@pytest.mark.db
async def test_suite_api_run_and_publish_gate(make_client, fake_agent):
    c, base, _ws, emp = await _employee(make_client)
    eid = emp["id"]
    r = await c.post(f"{base}/employees/{eid}/suites", json={"name": "Basics"})
    assert r.status_code == 201, r.text
    suite = r.json()
    names = [s["name"] for s in suite["scenarios"]]
    assert "Books a Cleaning" in names and "Asks for Front desk" in names

    # Keep three scenarios the fake handles.
    keep = [
        s
        for s in suite["scenarios"]
        if s["name"] in ("Books a Cleaning", "Asks for Front desk", "Asks when you're open")
    ]
    assert len(keep) == 3
    r = await c.put(f"{base}/suites/{suite['id']}/scenarios", json={"scenarios": keep})
    assert r.status_code == 200 and len(r.json()["scenarios"]) == 3

    # Gate: only admins (the owner here) can set it; publishing is then blocked.
    r = await c.patch(f"{base}/suites/{suite['id']}", json={"gate": True})
    assert r.json()["gate"] is True
    r = await c.post(f"{base}/employees/{eid}/publish", json={})
    assert r.status_code == 409 and "Basics" in r.json()["detail"]

    r = await c.post(f"{base}/suites/{suite['id']}/runs", json={"mode": "sip"})
    assert r.status_code == 409  # phone-line runs need the published version

    r = await c.post(f"{base}/suites/{suite['id']}/runs", json={})
    assert r.status_code == 202, r.text
    run = (await c.get(f"{base}/sim-runs/{r.json()['id']}")).json()
    assert run["status"] == "done", run
    assert run["summary"]["passed"] == 3 and run["summary"]["pass_rate"] == 1.0, run
    assert run["current"] is True
    assert all(x["conversation_id"] for x in run["results"])

    # The gate is satisfied for this exact draft...
    r = await c.post(f"{base}/employees/{eid}/publish", json={})
    assert r.status_code == 200, r.text
    # ...and closes again when the draft changes.
    cfg = r.json()["config"]
    cfg["persona"]["greeting"] = "Hello from {business}!"
    await c.patch(f"{base}/employees/{eid}", json={"config": cfg})
    assert (await c.post(f"{base}/employees/{eid}/publish", json={})).status_code == 409
    listed = (await c.get(f"{base}/employees/{eid}/suites")).json()
    assert listed[0]["last_run"]["current"] is False

    # Simulated conversations show up like any other.
    convs = (await c.get(f"{base}/conversations")).json()
    assert {x["channel"] for x in convs} == {"simulation"}


@pytest.mark.db
async def test_run_without_a_model_key_fails_cleanly(make_client):
    c, base, _ws, emp = await _employee(make_client)
    suite = (await c.post(f"{base}/employees/{emp['id']}/suites", json={})).json()
    r = await c.post(f"{base}/suites/{suite['id']}/runs", json={})
    run = (await c.get(f"{base}/sim-runs/{r.json()['id']}")).json()
    assert run["status"] == "failed" and "ANTHROPIC_API_KEY" in run["error"]


@pytest.mark.db
async def test_suites_are_tenant_scoped_and_role_checked(make_client, fake_agent):
    c, base, _ws, emp = await _employee(make_client)
    suite = (await c.post(f"{base}/employees/{emp['id']}/suites", json={})).json()
    run = (await c.post(f"{base}/suites/{suite['id']}/runs", json={})).json()

    other, obase, _ows, _oemp = await _employee(make_client)
    assert (await other.get(f"{obase}/employees/{emp['id']}/suites")).status_code == 404
    assert (await other.get(f"{obase}/sim-runs/{run['id']}")).status_code == 404
    assert (await other.post(f"{obase}/suites/{suite['id']}/runs", json={})).status_code == 404
    assert (await other.delete(f"{obase}/suites/{suite['id']}")).status_code == 404
    # Using their own slug against our suite id is still 404 (RLS + workspace check).
    assert (
        await other.patch(f"{obase}/suites/{suite['id']}", json={"name": "x"})
    ).status_code == 404


async def test_llm_caller_follows_the_model_and_hangs_up():
    from vap.sims.caller import CallerTurn, LLMCaller

    class Seq:
        name = "fake"

        def __init__(self):
            self.prompts = []
            self.answers = [
                CallerTurn(say="Hi, do you take walk-ins?", hang_up=False),
                CallerTurn(say="", hang_up=True),
            ]

        async def parse(self, *, system, prompt, schema, max_tokens=8000):
            self.prompts.append(prompt)
            return self.answers.pop(0)

    sc = Scenario(name="x", goal="Ask about walk-ins", persona="Busy parent")
    llm = Seq()
    caller = LLMCaller(sc, llm)
    assert await caller.next("Thanks for calling!") == "Hi, do you take walk-ins?"
    assert await caller.next("Yes we do.") is None
    assert "Busy parent" in llm.prompts[0] and "Agent: Yes we do." in llm.prompts[1]
    assert "You: Hi, do you take walk-ins?" in llm.prompts[1]
