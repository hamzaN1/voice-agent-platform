"""Knowledge through the API: sources, sync jobs, search, profile drafts, isolation."""

import uuid

import pytest

from conftest import new_workspace, signup
from knowledge_fakes import FakeStructuredLLM, fake_fetcher
from test_knowledge import ANSWER
from vap import llm as llm_mod
from vap.knowledge import service
from vap.voice.setup import load_draft
from vap.voice.tools import CallState, ToolRuntime

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def fake_web(monkeypatch):
    monkeypatch.setattr(service, "fetcher_factory", fake_fetcher)
    yield
    llm_mod.set_llm(None)


async def _owner(make_client, name="Harbor Plumbing"):
    c = make_client()
    await signup(c, "Ada", f"ada-{uuid.uuid4().hex[:6]}@example.com")
    ws = await new_workspace(c, name)
    return c, f"/api/w/{ws['slug']}", ws


async def test_website_import_drafts_a_profile(make_client):
    c, base, _ws = await _owner(make_client)
    llm_mod.set_llm(FakeStructuredLLM(ANSWER))
    r = await c.post(
        f"{base}/knowledge/sources",
        json={"kind": "website", "url": "www.harborplumbing.example", "draft_profile": True},
    )
    assert r.status_code == 201, r.text
    src = r.json()
    assert src["status"] == "ready" and src["url"] == "https://www.harborplumbing.example/"
    assert src["stats"] == {
        "documents": 6,
        "chunks": src["stats"]["chunks"],
        "skipped": src["stats"]["skipped"],
    }
    docs = (await c.get(f"{base}/knowledge/sources/{src['id']}/documents")).json()
    assert len(docs) == 6 and all(d["chunks"] >= 1 for d in docs)

    hits = (
        await c.post(f"{base}/knowledge/search", json={"query": "tankless water heater warranty"})
    ).json()
    assert hits[0]["url"].endswith("/services/water-heaters")

    draft = (await c.get(f"{base}/profile/draft")).json()
    assert draft["status"] == "ready"
    assert [s["name"] for s in draft["profile"]["services"]] == [
        "Drain cleaning",
        "Water heater installation",
    ]
    assert draft["citations"]["hours"] == ["https://harborplumbing.example/about"]

    # Apply only hours and contact; the rest of the profile stays as it was.
    r = await c.post(
        f"{base}/profile/drafts/{draft['id']}/apply", json={"sections": ["hours", "contact"]}
    )
    assert r.json()["status"] == "applied"
    prof = (await c.get(f"{base}/profile")).json()
    assert prof["profile"]["phone"] == "(207) 555-0143" and prof["profile"]["services"] == []
    assert set(prof["profile"]["hours"]) == {"mon", "tue", "wed", "thu"}
    assert prof["sources"]["hours"] == ["https://harborplumbing.example/about"]
    assert (await c.get(f"{base}/profile/draft")).json() is None
    r = await c.post(f"{base}/profile/drafts/{draft['id']}/apply", json={"sections": ["faqs"]})
    assert r.status_code == 409


async def test_draft_without_llm_key_fails_cleanly_but_indexes(make_client):
    c, base, _ws = await _owner(make_client)
    src = (
        await c.post(
            f"{base}/knowledge/sources",
            json={"kind": "website", "url": "harborplumbing.example", "draft_profile": True},
        )
    ).json()
    assert src["status"] == "ready"
    draft = (await c.get(f"{base}/profile/draft")).json()
    assert draft["status"] == "failed" and "ANTHROPIC_API_KEY" in draft["error"]
    # Re-draft later (e.g. after adding a key).
    llm_mod.set_llm(FakeStructuredLLM(ANSWER))
    r = await c.post(f"{base}/profile/drafts", json={"source_id": src["id"]})
    assert r.json()["status"] == "ready"


async def test_ssrf_and_bad_sites_are_refused(make_client):
    c, base, _ws = await _owner(make_client)
    for url in ["http://127.0.0.1:8700/", "internal.example", "ftp://harborplumbing.example"]:
        r = await c.post(f"{base}/knowledge/sources", json={"kind": "website", "url": url})
        assert r.status_code == 422, (url, r.text)
    # Passes the up-front check, but redirects inside: the job fails, nothing is indexed.
    r = await c.post(f"{base}/knowledge/sources", json={"kind": "website", "url": "evil.example"})
    src = r.json()
    assert src["status"] == "failed" and "private" in src["error"]


async def test_text_and_file_sources_resync_and_delete(make_client):
    c, base, _ws = await _owner(make_client)
    r = await c.post(
        f"{base}/knowledge/sources",
        json={
            "kind": "text",
            "name": "Pricing notes",
            "text": "Gas line inspection costs $95 and takes 45 minutes.",
        },
    )
    text_src = r.json()
    assert text_src["status"] == "ready"
    files = {
        "file": (
            "menu.md",
            b"# Seasonal offers\n\nBoiler tune-up special: $159 until November.",
            "text/markdown",
        )
    }
    r = await c.post(f"{base}/knowledge/files", files=files)
    assert r.status_code == 201, r.text
    file_src = r.json()
    r = await c.post(
        f"{base}/knowledge/files", files={"file": ("x.exe", b"MZ", "application/octet-stream")}
    )
    assert r.status_code == 422

    hits = (
        await c.post(f"{base}/knowledge/search", json={"query": "boiler tune-up special price"})
    ).json()
    assert hits[0]["source_id"] == file_src["id"] and "$159" in hits[0]["text"]

    r = await c.post(f"{base}/knowledge/sources/{text_src['id']}/sync")
    assert r.json()["status"] == "ready"
    assert (await c.delete(f"{base}/knowledge/sources/{file_src['id']}")).status_code == 204
    hits = (
        await c.post(f"{base}/knowledge/search", json={"query": "boiler tune-up special price"})
    ).json()
    assert all(h["source_id"] != file_src["id"] for h in hits)
    assert [s["name"] for s in (await c.get(f"{base}/knowledge/sources")).json()] == [
        "Pricing notes"
    ]


async def test_search_never_crosses_workspaces(make_client):
    a, base_a, _ = await _owner(make_client, "Alpha")
    b, base_b, _ = await _owner(make_client, "Beta")
    secret = "The alarm code for the back door is 4471."
    await a.post(
        f"{base_a}/knowledge/sources", json={"kind": "text", "name": "Secret", "text": secret}
    )
    await b.post(
        f"{base_b}/knowledge/sources",
        json={"kind": "text", "name": "Other", "text": "Opening hours are nine to five."},
    )
    hits = (
        await b.post(f"{base_b}/knowledge/search", json={"query": "alarm code back door", "k": 20})
    ).json()
    assert all("4471" not in h["text"] for h in hits)
    src_a = (await a.get(f"{base_a}/knowledge/sources")).json()[0]
    for method, path in [
        ("get", f"{base_b}/knowledge/sources/{src_a['id']}/documents"),
        ("post", f"{base_b}/knowledge/sources/{src_a['id']}/sync"),
        ("delete", f"{base_b}/knowledge/sources/{src_a['id']}"),
    ]:
        assert (await getattr(b, method)(path)).status_code == 404
    assert (await b.get(f"{base_a}/knowledge/sources")).status_code == 404


async def test_viewer_can_search_but_not_add(make_client):
    c, base, _ = await _owner(make_client)
    inv = (
        await c.post(f"{base}/invitations", json={"email": "viewer@example.com", "role": "viewer"})
    ).json()
    v = make_client()
    await signup(v, "Vi", "viewer@example.com")
    await v.post(f"/api/invitations/{inv['accept_url'].rsplit('/', 1)[1]}/accept")
    assert (await v.post(f"{base}/knowledge/search", json={"query": "x"})).status_code == 200
    r = await v.post(f"{base}/knowledge/sources", json={"kind": "text", "text": "hello there"})
    assert r.status_code == 403


async def test_employee_tool_searches_its_workspace(make_client):
    c, base, ws = await _owner(make_client)
    await c.post(
        f"{base}/knowledge/sources",
        json={
            "kind": "text",
            "name": "Warranty",
            "text": "Every water heater we install has a 10 year warranty on the tank.",
        },
    )
    emp = (await c.post(f"{base}/employees", json={"role": "receptionist"})).json()
    preview = (await c.get(f"{base}/employees/{emp['id']}/preview")).json()
    assert "search_knowledge" in [t["name"] for t in preview["tools"]]
    setup = await load_draft(uuid.UUID(ws["id"]), uuid.UUID(emp["id"]))
    rt = ToolRuntime(setup, CallState(), None, None)
    res = await rt.call("search_knowledge", {"query": "water heater warranty"})
    assert "10 year warranty" in res["results"][0]["text"]
