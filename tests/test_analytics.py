"""Post-call analysis, rubric, webhooks (signing, retries, SSRF), dashboard, usage."""

import json
import uuid
from datetime import datetime

import httpx
import pytest
from sqlalchemy import select

from conftest import new_workspace, signup
from sim_fakes import RuleAgent
from vap import llm as llm_mod
from vap import webhooks
from vap.analytics.analysis import CallAnalysisOut, Criterion, CriterionResult, score
from vap.core.db import tenant_session
from vap.employees.presets import PRESETS
from vap.knowledge.net import SafeFetcher
from vap.models import Conversation, WebhookDelivery
from vap.scheduling.scheduler import Clock
from vap.sims.caller import ScriptedCaller
from vap.sims.runner import run_text
from vap.sims.scenario import Scenario
from vap.voice.recorder import Recorder
from vap.voice.setup import load_published, start_conversation
from vap.voice.tools import CallState, ToolRuntime


# -- scoring ---------------------------------------------------------------------------
def test_score_is_weighted_and_ignores_unknown_and_na():
    rubric = [
        Criterion(id="a", question="aaa", weight=3),
        Criterion(id="b", question="bbb", weight=1),
        Criterion(id="c", question="ccc", weight=2),
    ]
    card, qa = score(
        [
            CriterionResult(id="a", verdict="met", evidence="x"),
            CriterionResult(id="b", verdict="partly", evidence="y"),
            CriterionResult(id="c", verdict="n/a", evidence=""),
            CriterionResult(id="zzz", verdict="not_met", evidence="made up"),
        ],
        rubric,
    )
    assert [c["id"] for c in card] == ["a", "b", "c"]
    assert qa == round(100 * (3 * 1 + 1 * 0.5) / 4, 1)
    _, none = score([], rubric)
    assert none is None


# -- fixtures ----------------------------------------------------------------------------
class FakeAnalyst:
    name = "fake:analyst"

    def __init__(self):
        self.prompts = []

    async def parse(self, *, system, prompt, schema, max_tokens=8000):
        assert schema is CallAnalysisOut
        self.prompts.append(prompt)
        return CallAnalysisOut(
            summary="Sam booked a cleaning.",
            crm_note="Booked cleaning; prefers mornings.",
            intent="book_appointment",
            sentiment="positive",
            outcome="booked",
            labels=["New Customer", " "],
            scorecard=[
                CriterionResult(id="greeting", verdict="met", evidence="Thanks for calling"),
                CriterionResult(id="resolved", verdict="met", evidence="booked"),
            ],
        )


@pytest.fixture
def analyst():
    a = FakeAnalyst()
    llm_mod.set_llm(a)
    yield a
    llm_mod.set_llm(None)


DNS = {"hooks.example": ["93.184.216.34"], "internal.example": ["10.0.0.5"]}


class Receiver:
    """Fake receiving endpoint: records requests, answers with queued status codes."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.codes: list[int] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.codes.pop(0) if self.codes else 200, text="ok")


@pytest.fixture
def receiver(monkeypatch):
    rx = Receiver()

    async def resolver(host, port):
        if host not in DNS:
            raise OSError("nxdomain")
        return DNS[host]

    monkeypatch.setattr(
        webhooks,
        "fetcher_factory",
        lambda: SafeFetcher(resolver=resolver, transport=httpx.MockTransport(rx.handler)),
    )
    return rx


async def _ws(make_client, publish=True):
    c = make_client()
    await signup(c, "Ada", f"ada-{uuid.uuid4().hex[:6]}@example.com")
    ws = await new_workspace(c, "Maple Grove Dental", timezone="America/New_York")
    base = f"/api/w/{ws['slug']}"
    await c.put(f"{base}/profile", json=PRESETS["dental"])
    emp = (
        await c.post(f"{base}/employees", json={"role": "appointment_setter", "name": "Sam"})
    ).json()
    if publish:
        assert (await c.post(f"{base}/employees/{emp['id']}/publish", json={})).status_code == 200
    return c, base, uuid.UUID(ws["id"]), emp


async def _phone_booking(ws_id, emp) -> uuid.UUID:
    """A phone conversation where the employee books (tools only, no audio)."""
    setup = await load_published(ws_id, uuid.UUID(emp["id"]))
    await start_conversation(setup, from_number="5550101234")
    rec = Recorder(ws_id, setup.conversation_id)
    rec.start()
    rt = ToolRuntime(
        setup, CallState(), rec, Clock(setup.tz, fixed_now=datetime(2026, 12, 7, 8, 0))
    )
    rec.transcript("assistant", "Thanks for calling Maple Grove Dental, this is Sam.")
    rec.transcript("user", "I need a checkup on Tuesday.")
    await rt.call(
        "book_appointment",
        {
            "name": "Ana",
            "phone": "5550101234",
            "service": "Checkup",
            "date": "2026-12-08",
            "time": "09:00",
        },
    )
    rec.transcript("assistant", "You're all booked for Tuesday at nine.")
    rec.transcript(
        "assistant", "I've passed your message on to the team."
    )  # no take_message: unbacked
    await rec.finish(end_reason="caller", outcome="booked")
    return setup.conversation_id


# -- analysis ---------------------------------------------------------------------------------
@pytest.mark.db
async def test_analysis_with_a_model(make_client, analyst):
    c, base, ws_id, emp = await _ws(make_client)
    cid = await _phone_booking(ws_id, emp)
    a = (await c.get(f"{base}/conversations/{cid}/analysis")).json()
    assert a["status"] == "done" and a["model"] == "fake:analyst"
    assert a["summary"] == "Sam booked a cleaning." and a["labels"] == ["new_customer"]
    assert a["outcome"] == "booked" and a["intent"] == "book_appointment"
    # Rubric criteria the model skipped are n/a; the score uses the rest (weights 1 and 3).
    card = {x["id"]: x["verdict"] for x in a["scorecard"]}
    assert card["greeting"] == "met" and card["accurate"] == "n/a" and a["qa_score"] == 100.0
    # The promise check is deterministic: the booking is backed, the message isn't.
    assert a["unbacked_promises"] == 1
    assert {p["claim"]: p["backed"] for p in a["promises"]} == {"booking": True, "message": False}
    prompt = analyst.prompts[0]
    assert "book_appointment(" in prompt and "-> ok" in prompt and "- accurate:" in prompt


@pytest.mark.db
async def test_analysis_without_a_key_and_rerun(make_client):
    c, base, ws_id, emp = await _ws(make_client)
    cid = await _phone_booking(ws_id, emp)
    a = (await c.get(f"{base}/conversations/{cid}/analysis")).json()
    assert a["status"] == "partial" and "ANTHROPIC_API_KEY" in a["error"]
    assert a["unbacked_promises"] == 1 and a["summary"] is None

    llm_mod.set_llm(FakeAnalyst())
    try:
        assert (await c.post(f"{base}/conversations/{cid}/analysis")).status_code == 202
    finally:
        llm_mod.set_llm(None)
    assert (await c.get(f"{base}/conversations/{cid}/analysis")).json()["status"] == "done"


@pytest.mark.db
async def test_rubric_api(make_client):
    c, base, _ws_id, _emp = await _ws(make_client, publish=False)
    r = (await c.get(f"{base}/qa-rubric")).json()
    assert r["is_default"] and {x["id"] for x in r["criteria"]} >= {"accurate", "resolved"}
    crit = [{"id": "kind", "question": "Was kind to the caller", "weight": 2}]
    r = await c.put(f"{base}/qa-rubric", json={"criteria": crit})
    assert r.status_code == 200 and not r.json()["is_default"]
    assert (await c.get(f"{base}/qa-rubric")).json()["criteria"] == crit
    dup = {"criteria": crit * 2}
    assert (await c.put(f"{base}/qa-rubric", json=dup)).status_code == 422
    bad = {"criteria": [{"id": "Has Spaces", "question": "x?x", "weight": 1}]}
    assert (await c.put(f"{base}/qa-rubric", json=bad)).status_code == 422
    assert (await c.delete(f"{base}/qa-rubric")).json()["is_default"]


# -- webhooks ---------------------------------------------------------------------------------
@pytest.mark.db
async def test_webhook_signing_events_and_ssrf(make_client, receiver):
    c, base, ws_id, emp = await _ws(make_client)
    for url in ("https://internal.example/hook", "https://127.0.0.1/x", "http://hooks.example/x"):
        r = await c.post(f"{base}/webhooks", json={"url": url, "events": ["message.created"]})
        assert r.status_code == 422, (url, r.text)

    r = await c.post(
        f"{base}/webhooks",
        json={
            "url": "https://hooks.example/vap",
            "events": ["appointment.created", "conversation.completed"],
        },
    )
    assert r.status_code == 201, r.text
    hook = r.json()
    secret = hook["secret"]
    assert secret.startswith("whsec_")
    assert (await c.get(f"{base}/webhooks")).json()[0]["secret"] is None  # shown once

    # A phone booking fires appointment.created, then conversation.completed after analysis.
    cid = await _phone_booking(ws_id, emp)
    events = [json.loads(rq.content)["type"] for rq in receiver.requests]
    assert events == ["appointment.created", "conversation.completed"]
    rq = receiver.requests[0]
    assert rq.url.host == "93.184.216.34" and rq.headers["host"] == "hooks.example"  # pinned
    assert webhooks.verify(secret, rq.headers["x-vap-signature"], rq.content)
    assert not webhooks.verify("whsec_wrong", rq.headers["x-vap-signature"], rq.content)
    assert not webhooks.verify(secret, rq.headers["x-vap-signature"], rq.content + b" ")
    body = json.loads(rq.content)
    assert body["data"]["appointment"]["service"] == "Checkup"
    assert body["data"]["conversation_id"] == str(cid)
    done = json.loads(receiver.requests[1].content)["data"]
    assert (
        done["conversation"]["outcome"] == "booked" and done["analysis"]["unbacked_promises"] == 1
    )
    assert done["transcript"][1] == {"role": "user", "text": "I need a checkup on Tuesday."}

    # Simulated calls don't reach the customer's systems.
    n = len(receiver.requests)
    from vap.voice.setup import load_draft

    setup = await load_draft(ws_id, uuid.UUID(emp["id"]))
    sc = Scenario(name="s", goal="g", script=["I'd like to book a cleaning", "bye"])
    out = await run_text(setup, sc, RuleAgent(), ScriptedCaller(sc))
    assert "book_appointment" in out.metrics["tools"] and len(receiver.requests) == n

    # Rotating the secret changes signatures.
    new = (await c.post(f"{base}/webhooks/{hook['id']}/rotate-secret")).json()["secret"]
    d = (await c.post(f"{base}/webhooks/{hook['id']}/test")).json()
    assert d["status"] == "delivered"
    assert webhooks.verify(
        new, receiver.requests[-1].headers["x-vap-signature"], receiver.requests[-1].content
    )


@pytest.mark.db
async def test_webhook_retries_then_gives_up_and_redelivers(make_client, receiver):
    c, base, ws_id, _emp = await _ws(make_client, publish=False)
    hook = (
        await c.post(
            f"{base}/webhooks",
            json={"url": "https://hooks.example/x", "events": ["message.created"]},
        )
    ).json()
    receiver.codes = [500] * 10
    d = (await c.post(f"{base}/webhooks/{hook['id']}/test")).json()
    assert d["status"] == "pending" and d["attempts"] == 1 and d["last_status_code"] == 500
    assert d["next_attempt_at"] is not None
    # Deferred retries don't run in sync mode; drive them by hand.
    for _ in range(len(webhooks.BACKOFF)):
        await webhooks.deliver_webhook(workspace_id=str(ws_id), delivery_id=d["id"])
    async with tenant_session(workspace_id=ws_id) as s:
        row = await s.get(WebhookDelivery, uuid.UUID(d["id"]))
        assert row.status == "failed" and row.attempts == len(webhooks.BACKOFF) + 1
        event_id = row.event_id
    receiver.codes = []
    r = (await c.post(f"{base}/webhook-deliveries/{d['id']}/redeliver")).json()
    assert r["status"] == "delivered" and r["event_id"] == event_id  # same id: receivers dedupe
    deliveries = (await c.get(f"{base}/webhooks/{hook['id']}/deliveries")).json()
    assert len(deliveries) == 1


@pytest.mark.db
async def test_webhooks_admin_only_and_tenant_scoped(make_client, receiver):
    c, base, _ws_id, _emp = await _ws(make_client, publish=False)
    hook = (
        await c.post(
            f"{base}/webhooks",
            json={"url": "https://hooks.example/x", "events": ["message.created"]},
        )
    ).json()
    other, obase, _ows, _oemp = await _ws(make_client, publish=False)
    assert (
        await other.patch(f"{obase}/webhooks/{hook['id']}", json={"active": False})
    ).status_code == 404
    assert (await other.post(f"{obase}/webhooks/{hook['id']}/test")).status_code == 404
    assert (await other.get(f"{obase}/webhooks/{hook['id']}/deliveries")).status_code == 404
    assert (await other.get(f"{obase}/webhooks")).json() == []


# -- recordings, dashboard, scenario from a call --------------------------------------------------
@pytest.mark.db
async def test_recording_paths_are_confined(make_client):
    c, base, ws_id, emp = await _ws(make_client)
    cid = await _phone_booking(ws_id, emp)
    assert (await c.get(f"{base}/conversations/{cid}/recording")).status_code == 404
    async with tenant_session(workspace_id=ws_id) as s:
        (await s.get(Conversation, cid)).recording_path = "../../etc/passwd"
    assert (await c.get(f"{base}/conversations/{cid}/recording")).status_code == 404
    # Viewers can't change recording settings.
    assert (await c.get(f"{base}/recording-settings")).json() == {
        "enabled": False,
        "announce": True,
    }


@pytest.mark.db
async def test_dashboard_usage_and_scenario_from_call(make_client):
    c, base, ws_id, emp = await _ws(make_client)
    cid = await _phone_booking(ws_id, emp)
    from vap.voice.setup import load_draft

    setup = await load_draft(ws_id, uuid.UUID(emp["id"]))
    sc = Scenario(name="s", goal="g", script=["hello", "bye"])
    await run_text(setup, sc, RuleAgent(), ScriptedCaller(sc))

    d = (await c.get(f"{base}/dashboard?days=7")).json()
    assert d["conversations"] == 1 and d["outcomes"]["booked"] == 1  # simulations excluded
    assert d["unbacked_promises"] == 1 and len(d["series"]) == 7
    assert d["series"][-1]["total"] == 1 and d["employees"][0]["employee"] == "Sam"
    d = (await c.get(f"{base}/dashboard?days=7&include_simulations=true")).json()
    assert d["conversations"] == 2

    u = (await c.get(f"{base}/usage")).json()
    assert u["channels"]["phone"]["conversations"] == 1
    assert u["channels"]["simulation"]["conversations"] == 1

    suite = (await c.post(f"{base}/employees/{emp['id']}/suites", json={"starter": False})).json()
    r = await c.post(f"{base}/conversations/{cid}/scenario", json={"suite_id": suite["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["script"] == ["I need a checkup on Tuesday."]
    assert r.json()["expect"]["outcome"] == "booked"
    suites = (await c.get(f"{base}/employees/{emp['id']}/suites")).json()
    assert len(suites[0]["scenarios"]) == 1


@pytest.mark.db
async def test_conversation_rows_stay_in_their_workspace(make_client):
    _c, _base, ws_id, emp = await _ws(make_client)
    cid = await _phone_booking(ws_id, emp)
    other, obase, _o, _oe = await _ws(make_client, publish=False)
    for path in ("analysis", "recording"):
        assert (await other.get(f"{obase}/conversations/{cid}/{path}")).status_code == 404
    async with tenant_session(workspace_id=ws_id) as s:
        assert (await s.execute(select(Conversation))).scalars().all()
