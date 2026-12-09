from datetime import date
from zoneinfo import ZoneInfo

import pytest

from vap.clinic.scheduling import BookingError, Clinic, Clock, normalize_service
from vap.store.db import Store

TODAY = date(2026, 12, 7)  # a Monday


@pytest.fixture
def clinic(tmp_path):
    return Clinic(Store(tmp_path / "t.db"), Clock(ZoneInfo("America/New_York"), TODAY))


def test_availability_respects_hours_and_lunch(clinic):
    res = clinic.check_availability("2026-12-08", "cleaning")  # Tuesday
    assert res["open"]
    assert "11:30" not in res["slots"]  # 60-min cleaning would run into lunch
    assert res["slots"][0] == "09:00"


def test_closed_sunday(clinic):
    res = clinic.check_availability("2026-12-13", "checkup")
    assert res["open"] is False and res["slots"] == []


def test_book_then_slot_taken(clinic):
    b = clinic.book("Dana Lee", "(555) 201-3344", "cleaning", "2026-12-08", "10:00")
    assert b["confirmation"].startswith("MG-")
    assert "10:00" not in clinic.check_availability("2026-12-08", "cleaning")["slots"]
    assert "10:30" not in clinic.check_availability("2026-12-08", "checkup")["slots"]
    with pytest.raises(BookingError):
        clinic.book("Other", "5559990000", "checkup", "2026-12-08", "10:30")
    assert clinic.find("555-201-3344")[0]["id"] == b["confirmation"]


def test_book_rejects_past_offgrid_and_after_close(clinic):
    with pytest.raises(BookingError):
        clinic.book("A", "5551234567", "checkup", "2026-12-01", "10:00")
    with pytest.raises(BookingError):
        clinic.book("A", "5551234567", "checkup", "2026-12-08", "10:15")
    with pytest.raises(BookingError):
        clinic.book("A", "5551234567", "cleaning", "2026-12-08", "16:30")


def test_time_formats_and_cancel(clinic):
    b = clinic.book("Sam", "5551112222", "checkup", "2026-12-09", "2:30 pm")
    assert b["time"] == "14:30"
    with pytest.raises(BookingError):
        clinic.cancel(b["confirmation"], "5550000000")
    assert (
        clinic.cancel(b["confirmation"].lower(), "555-111-2222")["cancelled"] == b["confirmation"]
    )
    assert clinic.find("5551112222") == []


def test_service_aliases():
    assert normalize_service("Check-up") == "checkup"
    assert normalize_service("teeth whitening") == "whitening consultation"
    with pytest.raises(BookingError):
        normalize_service("root canal")


def test_seed_is_deterministic(tmp_path):
    a = Clinic(Store(tmp_path / "a.db"), Clock(ZoneInfo("UTC"), TODAY))
    b = Clinic(Store(tmp_path / "b.db"), Clock(ZoneInfo("UTC"), TODAY))
    assert a.seed() == b.seed() > 0
    assert a.check_availability("2026-12-10", "checkup") == b.check_availability(
        "2026-12-10", "checkup"
    )
