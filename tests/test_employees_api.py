import uuid

import pytest

from conftest import new_workspace, signup
from vap.core import tokens
from vap.employees.presets import PRESETS

pytestmark = pytest.mark.db


async def _owner(make_client, name="Maple Grove Dental"):
    c = make_client()
    await signup(c, "Ada", f"ada-{uuid.uuid4().hex[:6]}@example.com")
    ws = await new_workspace(c, name, timezone="America/New_York", industry="dental")
    return c, ws["slug"]


async def test_catalog(client):
    roles = (await client.get("/api/roles")).json()
    assert [r["key"] for r in roles] == [
        "receptionist",
        "appointment_setter",
        "lead_qualifier",
        "after_hours",
        "support",
    ]
    assert roles[1]["default_config"]["skills"][1]["type"] == "booking"
    assert len((await client.get("/api/voices")).json()) >= 4
    assert set((await client.get("/api/presets")).json()) == set(PRESETS)


async def test_create_publish_version_flow(make_client):
    c, slug = await _owner(make_client)
    base = f"/api/w/{slug}"

    r = await c.post(f"{base}/employees", json={"role": "appointment_setter", "name": "Sam"})
    assert r.status_code == 201, r.text
    emp = r.json()
    assert emp["status"] == "draft" and emp["extension"] == "7000"
    assert emp["config"]["persona"]["name"] == "Sam"
    # Empty profile: publishing is blocked with readable reasons.
    assert emp["problems"]
    r = await c.post(f"{base}/employees/{emp['id']}/publish", json={})
    assert r.status_code == 409 and "no bookable services" in r.json()["detail"]

    profile = PRESETS["dental"]
    assert (await c.put(f"{base}/profile", json=profile)).status_code == 200
    r = await c.post(f"{base}/employees/{emp['id']}/publish", json={"notes": "first"})
    assert r.status_code == 200, r.text
    pub = r.json()
    assert pub["status"] == "live" and pub["published_version"] == 1
    assert not pub["has_unpublished_changes"] and not pub["problems"]

    # Edit the draft: live version unchanged until publish.
    cfg = pub["config"]
    cfg["persona"]["greeting"] = "Hi, {business} here, this is {name}."
    # The UI sends the name alongside the config (regression: audit got name twice).
    r = await c.patch(f"{base}/employees/{emp['id']}", json={"config": cfg, "name": "Sam"})
    assert r.status_code == 200, r.text
    assert r.json()["has_unpublished_changes"]
    preview = (await c.get(f"{base}/employees/{emp['id']}/preview")).json()
    assert preview["greeting"] == "Hi, Maple Grove Dental here, this is Sam."
    assert "book_appointment" in [t["name"] for t in preview["tools"]]
    r = await c.post(f"{base}/employees/{emp['id']}/publish", json={})
    assert r.json()["published_version"] == 2

    versions = (await c.get(f"{base}/employees/{emp['id']}/versions")).json()
    assert [v["version"] for v in versions] == [2, 1]
    v1 = (await c.get(f"{base}/employees/{emp['id']}/versions/1")).json()
    assert "Thanks for calling" in v1["config"]["persona"]["greeting"]
    assert "Sam" in v1["compiled_prompt"]

    # Roll back: restore v1 into the draft, publish as v3.
    r = await c.post(f"{base}/employees/{emp['id']}/versions/1/restore")
    assert r.json()["has_unpublished_changes"]
    r = await c.post(f"{base}/employees/{emp['id']}/publish", json={"notes": "rollback"})
    assert r.json()["published_version"] == 3

    # Profile edits after publishing are flagged.
    profile2 = {**profile, "address": "1 New Street"}
    await c.put(f"{base}/profile", json=profile2)
    assert (await c.get(f"{base}/employees/{emp['id']}")).json()["profile_changed_since_publish"]

    # Pause / resume, second employee gets the next extension.
    r = await c.patch(f"{base}/employees/{emp['id']}", json={"status": "paused"})
    assert r.json()["status"] == "paused"
    r = await c.post(f"{base}/employees", json={"role": "receptionist"})
    assert r.json()["extension"] == "7001" and r.json()["name"] == "Robin"
    lst = (await c.get(f"{base}/employees")).json()
    assert [e["extension"] for e in lst] == ["7000", "7001"]

    audit = [a["action"] for a in (await c.get(f"{base}/audit")).json()]
    assert audit.count("employee.published") == 3 and "employee.restored" in audit


async def test_config_validation(make_client):
    c, slug = await _owner(make_client)
    base = f"/api/w/{slug}"
    emp = (await c.post(f"{base}/employees", json={"role": "receptionist"})).json()
    cfg = emp["config"]
    bad = {**cfg, "persona": {**cfg["persona"], "voice": "nope"}}
    assert (await c.patch(f"{base}/employees/{emp['id']}", json={"config": bad})).status_code == 422
    bad = {**cfg, "role": "support"}
    assert (await c.patch(f"{base}/employees/{emp['id']}", json={"config": bad})).status_code == 422
    dup = {**cfg, "skills": [{"type": "knowledge"}, {"type": "knowledge"}]}
    assert (await c.patch(f"{base}/employees/{emp['id']}", json={"config": dup})).status_code == 422
    assert (await c.post(f"{base}/employees", json={"role": "wizard"})).status_code == 422
    bad_profile = {"hours": {"mon": [{"opens": "17:00", "closes": "09:00"}]}}
    assert (await c.put(f"{base}/profile", json=bad_profile)).status_code == 422


async def test_viewer_cannot_edit_and_test_call_token(make_client):
    c, slug = await _owner(make_client)
    base = f"/api/w/{slug}"
    emp = (await c.post(f"{base}/employees", json={"role": "receptionist"})).json()

    r = await c.post(f"{base}/employees/{emp['id']}/test-call", json={"target": "draft"})
    claims = tokens.verify(r.json()["token"])
    assert claims["kind"] == "test_call" and claims["emp"] == emp["id"]
    assert r.json()["offer_url"] == "/voice/webrtc/offer"
    r = await c.post(f"{base}/employees/{emp['id']}/test-call", json={"target": "published"})
    assert r.status_code == 409

    inv = (
        await c.post(f"{base}/invitations", json={"email": "v@example.com", "role": "viewer"})
    ).json()
    v = make_client()
    await signup(v, "Vi", "v@example.com")
    await v.post(f"/api/invitations/{inv['accept_url'].rsplit('/', 1)[1]}/accept")
    assert (await v.get(f"{base}/employees")).status_code == 200
    assert (await v.post(f"{base}/employees", json={"role": "support"})).status_code == 403
    assert (await v.put(f"{base}/profile", json={})).status_code == 403
    r = await v.post(f"{base}/employees/{emp['id']}/test-call", json={})
    assert r.status_code == 403


def test_tokens_reject_tampering():
    t = tokens.sign({"kind": "test_call", "ws": "a"}, ttl_s=60)
    body, sig = t.split(".")
    with pytest.raises(tokens.TokenError):
        tokens.verify(body + "." + sig[:-2] + "xx")
    with pytest.raises(tokens.TokenError):
        tokens.verify(tokens.sign({"kind": "x"}, ttl_s=-1))
