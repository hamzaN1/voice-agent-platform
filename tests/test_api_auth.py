import pytest

from conftest import new_workspace, signup

pytestmark = pytest.mark.db


async def test_signup_login_me_logout(client):
    user = await signup(client, "Ada", "Ada@Example.com")
    assert user["email"] == "ada@example.com"
    me = (await client.get("/api/auth/me")).json()
    assert me["user"]["name"] == "Ada" and me["workspaces"] == []

    assert (await client.post("/api/auth/logout")).status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 401

    r = await client.post(
        "/api/auth/login", json={"email": "ada@example.com", "password": "wrong-password"}
    )
    assert r.status_code == 401
    r = await client.post(
        "/api/auth/login", json={"email": "ADA@example.com", "password": "correct-horse-battery"}
    )
    assert r.status_code == 200
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_duplicate_email_and_weak_password(client):
    await signup(client, "Ada", "ada@example.com")
    r = await client.post(
        "/api/auth/signup",
        json={"name": "X", "email": "ADA@example.com", "password": "another-long-pass"},
    )
    assert r.status_code == 409
    r = await client.post(
        "/api/auth/signup", json={"name": "X", "email": "b@example.com", "password": "short"}
    )
    assert r.status_code == 422


async def test_unknown_email_login_is_401_not_404(client):
    r = await client.post(
        "/api/auth/login", json={"email": "nobody@example.com", "password": "whatever-pass"}
    )
    assert r.status_code == 401


async def test_csrf_header_required_for_mutations(client):
    r = await client.post(
        "/api/auth/signup",
        json={"name": "A", "email": "a@example.com", "password": "correct-horse-battery"},
        headers={"X-Requested-With": ""},
    )
    assert r.status_code == 403


async def test_login_rate_limited_per_email(client):
    await signup(client, "Ada", "ada@example.com")
    codes = []
    for _ in range(12):
        r = await client.post(
            "/api/auth/login", json={"email": "ada@example.com", "password": "wrong-password"}
        )
        codes.append(r.status_code)
    assert codes[:10] == [401] * 10
    assert codes[10] == 429 and "retry-after" in {k.lower() for k in r.headers}


async def test_workspace_create_slug_and_roles(client):
    await signup(client, "Ada", "ada@example.com")
    ws = await new_workspace(client, "Maple Grove Dental", timezone="America/New_York")
    assert ws["slug"] == "maple-grove-dental" and ws["role"] == "owner"
    ws2 = await new_workspace(client, "Maple Grove Dental")
    assert ws2["slug"].startswith("maple-grove-dental-") and ws2["slug"] != ws["slug"]
    r = await client.post("/api/workspaces", json={"name": "X", "timezone": "Mars/Base"})
    assert r.status_code == 422

    me = (await client.get("/api/auth/me")).json()
    assert [w["slug"] for w in me["workspaces"]] == [ws["slug"], ws2["slug"]]

    r = await client.patch(f"/api/w/{ws['slug']}", json={"name": "Maple Grove Family Dental"})
    assert r.status_code == 200 and r.json()["name"] == "Maple Grove Family Dental"
    audit = (await client.get(f"/api/w/{ws['slug']}/audit")).json()
    assert [a["action"] for a in audit] == ["workspace.updated", "workspace.created"]


async def test_invite_accept_and_role_enforcement(make_client):
    owner, bob = make_client(), make_client()
    await signup(owner, "Ada", "ada@example.com")
    ws = await new_workspace(owner, "Acme Plumbing")
    slug = ws["slug"]

    r = await owner.post(
        f"/api/w/{slug}/invitations", json={"email": "bob@example.com", "role": "viewer"}
    )
    assert r.status_code == 201
    token = r.json()["accept_url"].rsplit("/", 1)[1]

    preview = (await bob.get(f"/api/invitations/{token}")).json()
    assert preview["workspace_name"] == "Acme Plumbing" and preview["role"] == "viewer"

    # Wrong account can't accept
    carol = make_client()
    await signup(carol, "Carol", "carol@example.com")
    assert (await carol.post(f"/api/invitations/{token}/accept")).status_code == 403

    await signup(bob, "Bob", "bob@example.com")
    r = await bob.post(f"/api/invitations/{token}/accept")
    assert r.status_code == 200 and r.json()["role"] == "viewer"
    # Single use
    assert (await bob.post(f"/api/invitations/{token}/accept")).status_code == 404

    # Viewer: can read, can't change settings or invite
    assert (await bob.get(f"/api/w/{slug}")).status_code == 200
    assert (await bob.get(f"/api/w/{slug}/members")).status_code == 200
    assert (await bob.patch(f"/api/w/{slug}", json={"name": "Hacked"})).status_code == 403
    r = await bob.post(f"/api/w/{slug}/invitations", json={"email": "x@example.com"})
    assert r.status_code == 403

    # Owner promotes Bob to admin; admin still can't create owners
    bob_id = (await bob.get("/api/auth/me")).json()["user"]["id"]
    r = await owner.patch(f"/api/w/{slug}/members/{bob_id}", json={"role": "admin"})
    assert r.status_code == 200
    ada_id = (await owner.get("/api/auth/me")).json()["user"]["id"]
    assert (
        await bob.patch(f"/api/w/{slug}/members/{bob_id}", json={"role": "owner"})
    ).status_code == 403
    assert (await bob.delete(f"/api/w/{slug}/members/{ada_id}")).status_code == 403

    # The last owner can't leave or be demoted
    assert (await owner.delete(f"/api/w/{slug}/members/{ada_id}")).status_code == 409
    r = await owner.patch(f"/api/w/{slug}/members/{ada_id}", json={"role": "admin"})
    assert r.status_code == 409

    # Bob leaves
    assert (await bob.delete(f"/api/w/{slug}/members/{bob_id}")).status_code == 204
    assert (await bob.get(f"/api/w/{slug}")).status_code == 404
