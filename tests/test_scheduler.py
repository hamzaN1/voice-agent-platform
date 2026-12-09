import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from vap.core.db import tenant_session
from vap.employees.presets import preset_profile
from vap.scheduling.scheduler import BookingError, Clock, Scheduler

pytestmark = pytest.mark.db
TZ = ZoneInfo("America/New_York")
# Monday 2026-12-07, 08:00 local
CLOCK = Clock(TZ, fixed_now=datetime(2026, 12, 7, 8, 0))


@pytest.fixture
async def ws(clean_db, make_client):
    from conftest import new_workspace, signup

    c = make_client()
    await signup(c, "Ada", "ada@example.com")
    w = await new_workspace(c, "Maple Grove Dental", timezone="America/New_York")
    return uuid.UUID(w["id"])


def sched(s, ws_id, profile=None, **kw):
    return Scheduler(s, ws_id, profile or preset_profile("dental"), CLOCK, **kw)


async def test_availability_hours_lunch_and_closed(ws):
    async with tenant_session(workspace_id=ws) as s:
        tue = await sched(s, ws).availability("2026-12-08", "Checkup")
        assert tue["open"] and tue["slots"][0] == "09:00"
        assert tue["more_available"] > 0
        afternoon = await sched(s, ws).availability("2026-12-08", "cleaning", "afternoon")
        assert afternoon["slots"][0] == "13:00"
        # 60-min cleaning can't start at 11:30 (lunch at 12) or 16:30 (close at 17)
        allslots = await sched(s, ws).availability("2026-12-08", "Cleaning")
        full = allslots["slots"] + ["..."]
        assert "11:30" not in full
        sun = await sched(s, ws).availability("2026-12-13", "Checkup")
        assert sun == {"date": "2026-12-13", "weekday": "Sunday", "open": False, "slots": []}
        with pytest.raises(BookingError, match="Unknown service"):
            await sched(s, ws).availability("2026-12-08", "root canal")


async def test_book_conflict_capacity_and_cancel(ws):
    async with tenant_session(workspace_id=ws) as s:
        res = await sched(s, ws).book(
            name="Ana Lima",
            phone="(555) 010-1234",
            service="checkup",
            day="2026-12-08",
            at="9:00 am",
        )
        assert len(res["confirmation_code"]) == 6 and res["time"] == "09:00"
        with pytest.raises(BookingError, match="taken"):
            await sched(s, ws).book(
                name="Bo", phone="5550109999", service="Checkup", day="2026-12-08", at="09:00"
            )
        slots = (await sched(s, ws).availability("2026-12-08", "Checkup"))["slots"]
        assert "09:00" not in slots and "09:30" in slots

        found = await sched(s, ws).find("555-010-1234")
        assert [a["confirmation_code"] for a in found] == [res["confirmation_code"]]
        with pytest.raises(BookingError):
            await sched(s, ws).cancel(res["confirmation_code"], "5559999999")
        await sched(s, ws).cancel(res["confirmation_code"].lower(), "5550101234")
        assert "09:00" in (await sched(s, ws).availability("2026-12-08", "Checkup"))["slots"]

    # Capacity 2: two overlapping bookings fit, the third doesn't.
    profile = preset_profile("dental")
    profile.booking.capacity = 2
    async with tenant_session(workspace_id=ws) as s:
        for i in range(2):
            await sched(s, ws, profile).book(
                name=f"P{i}", phone="5550100000", service="Checkup", day="2026-12-09", at="10:00"
            )
        with pytest.raises(BookingError):
            await sched(s, ws, profile).book(
                name="P3", phone="5550100000", service="Checkup", day="2026-12-09", at="10:00"
            )


async def test_booking_rules(ws):
    async with tenant_session(workspace_id=ws) as s:
        sc = sched(s, ws)
        for kwargs, msg in [
            ({"day": "2026-12-06", "at": "10:00"}, "passed"),
            ({"day": "2026-12-07", "at": "08:30"}, "too soon"),
            ({"day": "2026-12-08", "at": "09:10"}, "every 30 minutes"),
            ({"day": "2026-12-08", "at": "16:45"}, "every 30 minutes"),
            ({"day": "2026-12-13", "at": "10:00"}, "closed"),
            ({"day": "2027-06-01", "at": "10:00"}, "days ahead"),
            ({"day": "2026-12-08", "at": "25:00"}, "Times must"),
        ]:
            with pytest.raises(BookingError, match=msg):
                await sc.book(name="X", phone="5550100000", service="Checkup", **kwargs)
        with pytest.raises(BookingError, match="whole appointment"):
            await sc.book(
                name="X", phone="5550100000", service="Cleaning", day="2026-12-08", at="11:30"
            )
        with pytest.raises(BookingError, match="phone"):
            await sc.book(name="X", phone="12", service="Checkup", day="2026-12-08", at="10:00")


async def test_allowed_services_restrict_booking(ws):
    async with tenant_session(workspace_id=ws) as s:
        sc = sched(s, ws, allowed_services=["Checkup"])
        await sc.availability("2026-12-08", "Checkup")
        with pytest.raises(BookingError, match="Options: Checkup"):
            await sc.availability("2026-12-08", "Cleaning")


async def test_times_stored_in_business_timezone(ws):
    from sqlalchemy import select

    from vap.models import Appointment

    async with tenant_session(workspace_id=ws) as s:
        await sched(s, ws).book(
            name="Ana", phone="5550101234", service="Checkup", day="2026-12-08", at="09:00"
        )
        appt = (await s.execute(select(Appointment))).scalar_one()
        assert appt.starts_at.astimezone(ZoneInfo("UTC")).hour == 14  # 09:00 EST = 14:00 UTC
