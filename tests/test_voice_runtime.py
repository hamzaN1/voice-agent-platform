"""Voice runtime against Postgres: routing, tools, and a full phone call (fake AI)."""

import asyncio
import uuid
import wave
from datetime import datetime

import httpx
import pytest
from sqlalchemy import select

from conftest import new_workspace, signup
from vap.audiosocket import protocol
from vap.audiosocket.protocol import Kind
from vap.config import get_settings
from vap.core.db import tenant_session
from vap.employees.presets import PRESETS
from vap.models import Contact, Conversation, Message, ToolCall, Turn
from vap.scheduling.scheduler import Clock
from vap.voice.recorder import Recorder
from vap.voice.server import VoiceServer
from vap.voice.setup import load_draft, load_published, route_extension, start_conversation
from vap.voice.tools import CallState, ToolRuntime

pytestmark = pytest.mark.db


async def _published_employee(make_client, role="appointment_setter", transfer=False):
    c = make_client()
    await signup(c, "Ada", f"ada-{uuid.uuid4().hex[:6]}@example.com")
    ws = await new_workspace(c, "Maple Grove Dental", timezone="America/New_York")
    base = f"/api/w/{ws['slug']}"
    await c.put(f"{base}/profile", json=PRESETS["dental"])
    emp = (await c.post(f"{base}/employees", json={"role": role, "name": "Sam"})).json()
    if transfer:
        cfg = emp["config"]
        for s in cfg["skills"]:
            if s["type"] == "transfer":
                s["targets"] = [{"label": "Front desk", "number": "6002"}]
        await c.patch(f"{base}/employees/{emp['id']}", json={"config": cfg})
    r = await c.post(f"{base}/employees/{emp['id']}/publish", json={})
    assert r.status_code == 200, r.text
    return c, base, uuid.UUID(ws["id"]), r.json()


async def test_routing_and_cache_invalidation(make_client):
    c, base, ws_id, emp = await _published_employee(make_client)
    routed = await route_extension(emp["extension"])
    assert routed == (ws_id, uuid.UUID(emp["id"]))
    assert await route_extension("7999") is None

    setup = await load_published(*routed)
    assert setup.version == 1 and setup.compiled.greeting.startswith("Thanks for calling")
    assert "Maple Grove Dental" in setup.keyterms() and "Cleaning" in setup.keyterms()

    # Pausing must take effect immediately (cache invalidated).
    await c.patch(f"{base}/employees/{emp['id']}", json={"status": "paused"})
    assert await load_published(*routed) is None
    await c.patch(f"{base}/employees/{emp['id']}", json={"status": "live"})
    assert (await load_published(*routed)).version == 1

    draft = await load_draft(*routed)
    assert draft.version_id is None and draft.channel == "webcall"


async def test_tool_runtime_records_everything(make_client):
    _c, _base, ws_id, emp = await _published_employee(
        make_client, role="receptionist", transfer=True
    )
    setup = await load_published(ws_id, uuid.UUID(emp["id"]))
    await start_conversation(setup, from_number="5550101234", to_number=emp["extension"])
    state = CallState()
    recorder = Recorder(ws_id, setup.conversation_id)
    recorder.start()
    clock = Clock(setup.tz, fixed_now=datetime(2026, 12, 7, 8, 0))
    rt = ToolRuntime(setup, state, recorder, clock)

    # Receptionist has no booking skill: the tool isn't offered.
    res = await rt.call("book_appointment", {"name": "x"})
    assert "not available" in res["error"]

    res = await rt.call(
        "take_message",
        {
            "name": "Ana Lima",
            "phone": "555 010 1234",
            "message": "Bad toothache, pain since Sunday",
        },
    )
    assert res["ok"]
    res = await rt.call("take_message", {"name": "Ana", "phone": "12", "message": "hi"})
    assert "seven digits" in res["error"]
    res = await rt.call("transfer_call", {"target": "Accounts", "reason": "billing"})
    assert "no one called" in res["error"]
    res = await rt.call("transfer_call", {"target": "front desk", "reason": "asked for a person"})
    assert res == {"ok": True, "transferring_to": "Front desk"}
    assert state.next_action == "transfer:6002" and state.outcome() == "transferred"
    await recorder.finish(outcome=state.outcome(), end_reason="transfer")

    async with tenant_session(workspace_id=ws_id) as s:
        calls = (await s.execute(select(ToolCall).order_by(ToolCall.at))).scalars().all()
        assert [(t.name, t.ok) for t in calls] == [
            ("book_appointment", False),
            ("take_message", True),
            ("take_message", False),
            ("transfer_call", False),
            ("transfer_call", True),
        ]
        msg = (await s.execute(select(Message))).scalar_one()
        assert msg.phone == "5550101234" and not msg.urgent  # receptionist has no keywords
        contact = (await s.execute(select(Contact))).scalar_one()
        assert contact.name == "Ana Lima"
        conv = await s.get(Conversation, setup.conversation_id)
        assert conv.outcome == "transferred" and conv.ended_at is not None


async def test_booking_through_runtime(make_client):
    _c, _base, ws_id, emp = await _published_employee(make_client)
    setup = await load_published(ws_id, uuid.UUID(emp["id"]))
    await start_conversation(setup, from_number="5550101234")
    state = CallState()
    rt = ToolRuntime(setup, state, None, Clock(setup.tz, fixed_now=datetime(2026, 12, 7, 8, 0)))
    avail = await rt.call("check_availability", {"date": "2026-12-08", "service": "Checkup"})
    assert avail["slots"][0] == "09:00"
    booked = await rt.call(
        "book_appointment",
        {
            "name": "Ana",
            "phone": "5550101234",
            "service": "Checkup",
            "date": "2026-12-08",
            "time": "09:00",
        },
    )
    assert len(booked["confirmation_code"]) == 6 and state.outcome() == "booked"
    found = await rt.call("find_appointments", {"phone": "555-010-1234"})
    assert found["appointments"][0]["confirmation_code"] == booked["confirmation_code"]


async def test_phone_call_end_to_end(make_client):
    from fakes import FakeServices

    c, base, ws_id, emp = await _published_employee(make_client)
    r = await c.put(f"{base}/recording-settings", json={"enabled": True, "announce": False})
    assert r.status_code == 200
    fakes = FakeServices()
    server = VoiceServer(get_settings(), services=fakes)
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.api), base_url="http://v")

    assert (await http.get("/asterisk/call-start", params={"exten": "7999"})).text == ""
    r = await http.get(
        "/asterisk/call-start",
        params={"exten": emp["extension"], "caller": "5550101234", "channel": "PJSIP/6001-0001"},
    )
    conv_id = r.text
    assert uuid.UUID(conv_id)

    tcp = await asyncio.start_server(server.handle_connection, "127.0.0.1", 0)
    port = tcp.sockets[0].getsockname()[1]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(protocol.encode_uuid(uuid.UUID(conv_id)))
    await writer.drain()

    # The caller hears the greeting (fake TTS tone), paced as 20 ms frames.
    audio = b""
    deadline = asyncio.get_running_loop().time() + 6
    while asyncio.get_running_loop().time() < deadline and len(audio) < 320 * 25:
        m = await asyncio.wait_for(protocol.read_message(reader), 5)
        if m and m.kind == Kind.AUDIO:
            audio += m.payload
    assert len(audio) >= 320 * 25
    greeting = fakes.created[0].tts.spoken[0]
    assert greeting.startswith("Thanks for calling Maple Grove Dental, this is Sam")
    # Prompt = compiled version + per-call context (caller id, dates).
    assert "Caller ID: 5550101234" in fakes.systems[0]
    assert "check_availability" in fakes.created[0].llm._functions

    writer.write(protocol.encode_hangup())
    await writer.drain()
    writer.close()
    for _ in range(100):
        async with tenant_session(workspace_id=ws_id) as s:
            conv = await s.get(Conversation, uuid.UUID(conv_id))
            if conv.ended_at:
                break
        await asyncio.sleep(0.1)
    assert conv.ended_at and conv.end_reason == "caller" and conv.outcome == "answered"
    assert conv.channel == "phone" and conv.to_number == emp["extension"]
    assert conv.meta["llm"] == "fake"
    async with tenant_session(workspace_id=ws_id) as s:
        turns = (
            (await s.execute(select(Turn).where(Turn.conversation_id == conv.id))).scalars().all()
        )
    assert turns and turns[0].idx == 0 and turns[0].ttfa_ms is not None
    assert (await http.get("/asterisk/call-next", params={"uuid": conv_id})).text == "hangup"

    # Recorded in stereo (caller left, employee right), served to the workspace only.
    assert conv.recording_path == f"{ws_id}/{conv_id}.wav"
    path = get_settings().recordings_dir / conv.recording_path
    with wave.open(str(path)) as w:
        assert w.getnchannels() == 2 and w.getnframes() > 0
    r = await c.get(f"{base}/conversations/{conv_id}/recording")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"

    # Analysed after the call: no model key here, so only the deterministic checks ran.
    analysis = (await c.get(f"{base}/conversations/{conv_id}/analysis")).json()
    assert analysis["status"] in ("done", "partial") and analysis["unbacked_promises"] == 0
    tcp.close()
    await http.aclose()


async def test_webrtc_offer_rejects_bad_tokens(make_client):
    from vap.core import tokens

    server = VoiceServer(get_settings())
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.api), base_url="http://v")
    body = {"sdp": "v=0", "type": "offer"}
    r = await http.post("/voice/webrtc/offer", json={**body, "token": "garbage"})
    assert r.status_code == 401
    r = await http.post(
        "/voice/webrtc/offer", json={**body, "token": tokens.sign({"kind": "other"})}
    )
    assert r.status_code == 401
    await http.aclose()
