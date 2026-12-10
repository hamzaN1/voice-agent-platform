"""Workspace SIP trunks (rendered into Asterisk config) and DID routing."""

import uuid

import pytest
from sqlalchemy import select

from conftest import new_workspace, signup
from vap.core.crypto import decrypt
from vap.core.db import system_session
from vap.employees.presets import PRESETS
from vap.models import SipTrunk
from vap.telephony import trunks
from vap.telephony.trunks import (
    RenderedTrunk,
    TrunkError,
    config_path,
    e164_digits,
    render,
    valid_host,
    valid_username,
)
from vap.voice.setup import route_extension, trunk_endpoint_name


def _t(**kw) -> RenderedTrunk:
    base = dict(
        endpoint="trunk-abc",
        workspace="w",
        host="sip.carrier.example",
        port=5060,
        transport="udp",
        username="acct1",
        password="pw",
        register=True,
        caller_id=None,
    )
    return RenderedTrunk(**{**base, **kw})


def test_render_escapes_and_validates():
    text = render([_t(password="a;b\\c")])
    assert "password=a\\;b\\\\c" in text
    assert "set_var=VAP_TRUNK=trunk-abc" in text and "context=from-trunk" in text
    assert "[trunk-abc-reg]" in text
    assert "[trunk-abc-reg]" not in render([_t(register=False)])
    with pytest.raises(TrunkError):
        render([_t(password="x\n[evil]\ntype=endpoint")])
    for bad in ("sip.example.com\n[x]", "-bad.example", "a b.example", "10.0.0.5", "127.0.0.1"):
        with pytest.raises(TrunkError):
            valid_host(bad)
    assert valid_host("SIP.Carrier.Example") == "sip.carrier.example"
    assert valid_host("8.8.8.8") == "8.8.8.8"
    with pytest.raises(TrunkError):
        valid_username("acct\nx")
    assert e164_digits("+1 (555) 010-0142") == "15550100142"
    with pytest.raises(TrunkError):
        e164_digits("12345")


async def _admin_ws(make_client, name="Harbor Plumbing"):
    c = make_client()
    await signup(c, "Noor", f"noor-{uuid.uuid4().hex[:6]}@example.com")
    ws = await new_workspace(c, name, timezone="America/New_York")
    base = f"/api/w/{ws['slug']}"
    await c.put(f"{base}/profile", json=PRESETS["dental"])
    return c, base, ws


@pytest.fixture
def reloads(monkeypatch):
    calls: list[int] = []

    async def fake():
        calls.append(1)

    monkeypatch.setattr(trunks, "reloader", fake)
    return calls


TRUNK = {"host": "sip.carrier.example", "username": "harbor-01", "caller_id": "+1 555 010 0100"}


@pytest.mark.db
async def test_trunk_api_encrypts_renders_and_reloads(make_client, reloads):
    c, base, ws = await _admin_ws(make_client)
    assert (await c.get(f"{base}/sip-trunk")).json() is None
    r = await c.put(f"{base}/sip-trunk", json=TRUNK)
    assert r.status_code == 422 and "password" in r.text
    r = await c.put(f"{base}/sip-trunk", json={**TRUNK, "host": "192.168.1.10", "password": "x"})
    assert r.status_code == 422 and "public" in r.text

    r = await c.put(f"{base}/sip-trunk", json={**TRUNK, "password": "s3cret;pw"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert "password" not in out and out["caller_id"] == "15550100100"
    assert out["endpoint"] == trunk_endpoint_name(uuid.UUID(ws["id"]))
    async with system_session() as s:
        row = (await s.execute(select(SipTrunk))).scalar_one()
        assert "s3cret" not in row.password_enc and decrypt(row.password_enc) == "s3cret;pw"
    text = config_path().read_text()
    assert f"[{out['endpoint']}]" in text and r"password=s3cret\;pw" in text
    assert reloads == [1]
    got = (await c.get(f"{base}/sip-trunk")).json()
    assert got["applied_at"] and got["apply_error"] is None

    # Saving without a password keeps it; an unchanged config doesn't reload Asterisk.
    assert (await c.put(f"{base}/sip-trunk", json=TRUNK)).status_code == 200
    assert reloads == [1] and r"password=s3cret\;pw" in config_path().read_text()

    # A failing reload is reported, not raised.
    async def broken():
        raise RuntimeError("connection refused")

    trunks.reloader = broken
    await c.put(f"{base}/sip-trunk", json={**TRUNK, "port": 5080})
    got = (await c.get(f"{base}/sip-trunk")).json()
    assert "didn't reload" in got["apply_error"] and got["port"] == 5080

    # Viewers and other workspaces see nothing.
    owner_slug = ws["slug"]
    r = await c.post(
        f"/api/w/{owner_slug}/invitations", json={"email": "vi@example.com", "role": "viewer"}
    )
    token = r.json()["accept_url"].rsplit("/", 1)[1]
    viewer = make_client()
    await signup(viewer, "Vi", "vi@example.com")
    await viewer.post(f"/api/invitations/{token}/accept")
    assert (await viewer.get(f"{base}/sip-trunk")).status_code == 403
    assert (await viewer.put(f"{base}/sip-trunk", json=TRUNK)).status_code == 403
    other, obase, _ = await _admin_ws(make_client, "Other Co")
    assert (await other.get(f"{obase}/sip-trunk")).json() is None

    calls: list[int] = []

    async def ok():
        calls.append(1)

    trunks.reloader = ok
    assert (await c.delete(f"{base}/sip-trunk")).status_code == 204
    assert out["endpoint"] not in config_path().read_text() and calls == [1]


@pytest.mark.db
async def test_did_routing_is_scoped_to_the_trunks_workspace(make_client, reloads):
    c, base, ws = await _admin_ws(make_client)
    emp = (
        await c.post(f"{base}/employees", json={"role": "appointment_setter", "name": "Sam"})
    ).json()
    assert (await c.post(f"{base}/employees/{emp['id']}/publish", json={})).status_code == 200
    r = await c.post(f"{base}/phone-numbers", json={"number": "+1 555 010 0142"})
    assert r.status_code == 201
    num = r.json()
    assert num["kind"] == "did" and num["number"] == "15550100142" and num["employee_id"] is None
    # Unassigned numbers don't answer.
    assert await route_extension("15550100142") is None
    r = await c.patch(f"{base}/phone-numbers/{num['id']}", json={"employee_id": emp["id"]})
    assert r.status_code == 200

    ws_id, emp_id = uuid.UUID(ws["id"]), uuid.UUID(emp["id"])
    own = trunk_endpoint_name(ws_id)
    assert await route_extension("+15550100142") == (ws_id, emp_id)
    assert await route_extension("15550100142", trunk=own) == (ws_id, emp_id)
    # National format from the carrier still matches, on the workspace's own trunk only.
    assert await route_extension("5550100142", trunk=own) == (ws_id, emp_id)
    assert await route_extension("5550100142") is None

    other, obase, ows = await _admin_ws(make_client, "Other Co")
    theirs = trunk_endpoint_name(uuid.UUID(ows["id"]))
    assert await route_extension("15550100142", trunk=theirs) is None
    assert await route_extension("5550100142", trunk=theirs) is None
    r = await other.post(f"{obase}/phone-numbers", json={"number": "15550100142"})
    assert r.status_code == 409 and "already in use" in r.text
    assert (
        await other.patch(f"{obase}/phone-numbers/{num['id']}", json={"employee_id": None})
    ).status_code == 404
    assert (await other.delete(f"{obase}/phone-numbers/{num['id']}")).status_code == 404
    listed = (await other.get(f"{obase}/phone-numbers")).json()
    assert all(n["number"] != "15550100142" for n in listed)

    # Extensions are listed but managed by their employee.
    mine = (await c.get(f"{base}/phone-numbers")).json()
    ext = next(n for n in mine if n["kind"] == "extension")
    assert (await c.delete(f"{base}/phone-numbers/{ext['id']}")).status_code == 404

    # Deleting the employee leaves the number, unassigned.
    assert (await c.delete(f"{base}/employees/{emp['id']}")).status_code == 204
    mine = (await c.get(f"{base}/phone-numbers")).json()
    assert [n["employee_id"] for n in mine] == [None]


def test_transfer_dial_strings():
    from types import SimpleNamespace

    from vap.voice.tools import dial_string

    own = SimpleNamespace(trunk_endpoint="trunk-0123456789ab")
    platform = SimpleNamespace(trunk_endpoint=None)
    assert dial_string("6002", own) == "PJSIP/6002"
    assert dial_string("+1 (555) 010-0199", own) == "PJSIP/+15550100199@trunk-0123456789ab"
    assert dial_string("555 010 0199", platform) == "PJSIP/5550100199@trunk"
