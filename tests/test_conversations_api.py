import json
import uuid

import pytest

from conftest import new_workspace, signup
from vap.core import events
from vap.employees.presets import PRESETS
from vap.voice.recorder import Recorder
from vap.voice.setup import load_draft, start_conversation

pytestmark = pytest.mark.db


async def _sse(client, url, headers=None) -> list[tuple[str | None, dict]]:
    out, last_id = [], None
    async with client.stream("GET", url, headers=headers or {}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        async for line in r.aiter_lines():
            if line.startswith("id: "):
                last_id = line[4:]
            elif line.startswith("data: "):
                out.append((last_id, json.loads(line[6:])))
    return out


async def test_conversation_record_and_live_events(make_client):
    c = make_client()
    await signup(c, "Ada", f"ada-{uuid.uuid4().hex[:6]}@example.com")
    ws = await new_workspace(c, "Maple Grove Dental", timezone="America/New_York")
    base = f"/api/w/{ws['slug']}"
    await c.put(f"{base}/profile", json=PRESETS["dental"])
    emp = (await c.post(f"{base}/employees", json={"role": "receptionist"})).json()

    setup = await load_draft(uuid.UUID(ws["id"]), uuid.UUID(emp["id"]))
    await start_conversation(setup, meta={"started_by": "test"})
    cid = setup.conversation_id
    rec = Recorder(setup.workspace_id, cid)
    rec.start()
    rec.turn({"idx": 0, "bot_text": "Thanks for calling!", "ttfa_ms": 612.4})
    rec.turn(
        {
            "idx": 1,
            "user_text": "Are you open Saturday?",
            "bot_text": "Yes, 9 to 1.",
            "ttfa_ms": 800.6,
        }
    )
    rec.tool_call("take_message", {"name": "Ana"}, {"ok": True}, True, 12)
    await rec.finish(end_reason="caller", outcome="answered")

    # Live stream replays everything, in order, and closes on "ended".
    evs = await _sse(c, f"{base}/conversations/{cid}/events")
    types = [e["type"] for _, e in evs]
    assert types == ["turn", "transcript", "turn", "transcript", "transcript", "tool", "ended"]
    assert evs[0][1]["ttfa_ms"] == 612

    # Detail has the durable record; list shows the conversation.
    d = (await c.get(f"{base}/conversations/{cid}")).json()
    assert d["channel"] == "webcall" and d["outcome"] == "answered" and d["ended_at"]
    assert [t["idx"] for t in d["turns"]] == [0, 1]
    assert [s["role"] for s in d["transcript"]] == ["assistant", "user", "assistant"]
    assert d["tool_calls"][0]["name"] == "take_message"
    lst = (await c.get(f"{base}/conversations", params={"employee_id": emp["id"]})).json()
    assert [x["id"] for x in lst] == [str(cid)]


async def test_events_resume_after_last_event_id(make_client):
    c = make_client()
    await signup(c, "Ada", f"ada-{uuid.uuid4().hex[:6]}@example.com")
    ws = await new_workspace(c, "Acme")
    base = f"/api/w/{ws['slug']}"
    emp = (await c.post(f"{base}/employees", json={"role": "support"})).json()
    setup = await load_draft(uuid.UUID(ws["id"]), uuid.UUID(emp["id"]))
    await start_conversation(setup)
    cid = setup.conversation_id
    for i in range(3):
        await events.publish(setup.workspace_id, cid, {"type": "transcript", "text": str(i)})
    await events.publish(setup.workspace_id, cid, {"type": "ended"})

    first = await _sse(c, f"{base}/conversations/{cid}/events")
    second_id = first[1][0]
    resumed = await _sse(c, f"{base}/conversations/{cid}/events", {"Last-Event-ID": second_id})
    assert [e.get("text") for _, e in resumed] == ["2", None]
