"""Two tenants must not see or touch each other's data.

Checked at two layers: the API (404 across tenants) and Postgres RLS directly
(the app role sees nothing without the right workspace context, even with a
query that forgets the workspace filter). Extended as resources are added.
"""

import pytest
from sqlalchemy import func, select, text

from conftest import new_workspace, signup

pytestmark = pytest.mark.db


async def _two_tenants(make_client):
    a, b = make_client(), make_client()
    await signup(a, "Ada", "ada@example.com")
    await signup(b, "Bo", "bo@example.com")
    wa = await new_workspace(a, "Alpha Dental")
    wb = await new_workspace(b, "Beta Salon")
    return a, b, wa, wb


async def test_api_cross_tenant_access_is_404(make_client):
    a, b, wa, wb = await _two_tenants(make_client)
    sa = wa["slug"]
    for method, path, body in [
        ("GET", f"/api/w/{sa}", None),
        ("PATCH", f"/api/w/{sa}", {"name": "pwned"}),
        ("GET", f"/api/w/{sa}/members", None),
        ("GET", f"/api/w/{sa}/invitations", None),
        ("POST", f"/api/w/{sa}/invitations", {"email": "x@example.com"}),
        ("GET", f"/api/w/{sa}/audit", None),
    ]:
        r = await b.request(method, path, json=body)
        assert r.status_code == 404, (method, path, r.status_code)
    # Resources inside A's workspace: B gets 404 for A's ids even via B's own slug.
    emp = (await a.post(f"/api/w/{sa}/employees", json={"role": "receptionist"})).json()
    sb = wb["slug"]
    for path in [
        f"/api/w/{sa}/employees",
        f"/api/w/{sa}/profile",
        f"/api/w/{sa}/conversations",
        f"/api/w/{sa}/appointments",
        f"/api/w/{sb}/employees/{emp['id']}",
        f"/api/w/{sb}/employees/{emp['id']}/versions",
        f"/api/w/{sb}/employees/{emp['id']}/preview",
    ]:
        r = await b.get(path)
        assert r.status_code == 404, (path, r.status_code)
    r = await b.post(f"/api/w/{sb}/employees/{emp['id']}/test-call", json={})
    assert r.status_code == 404
    assert (await b.get(f"/api/w/{sb}/employees")).json() == []

    me = (await b.get("/api/auth/me")).json()
    assert [w["slug"] for w in me["workspaces"]] == [wb["slug"]]
    assert (await a.get(f"/api/w/{sa}")).json()["name"] == "Alpha Dental"


async def test_rls_hides_other_tenants_rows(make_client):
    import uuid

    from vap.core.db import tenant_session
    from vap.models import AuditLog, Membership, Workspace

    _, _, wa, wb = await _two_tenants(make_client)
    ida, idb = uuid.UUID(wa["id"]), uuid.UUID(wb["id"])

    # No tenant context: the app role sees nothing at all.
    async with tenant_session() as s:
        for model in (Workspace, Membership, AuditLog):
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() == 0

    # Workspace A context, unfiltered query: only A's rows.
    async with tenant_session(workspace_id=ida) as s:
        names = (await s.execute(select(Workspace.name))).scalars().all()
        assert names == ["Alpha Dental"]
        ws_ids = set((await s.execute(select(AuditLog.workspace_id))).scalars())
        assert ws_ids == {ida}

    # Writing into another tenant from A's context is rejected by WITH CHECK.
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError):
        async with tenant_session(workspace_id=ida) as s:
            s.add(AuditLog(workspace_id=idb, action="evil"))
            await s.flush()

    # And updates of B's rows from A's context touch nothing.
    async with tenant_session(workspace_id=ida) as s:
        res = await s.execute(
            text("UPDATE workspaces SET name = 'pwned' WHERE id = :id"), {"id": idb}
        )
        assert res.rowcount == 0
