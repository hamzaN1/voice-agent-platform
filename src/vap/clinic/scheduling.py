"""Maple Grove Dental: a fictional clinic's booking backend.

Single dentist chair, 30-minute grid. The agent's tools call these functions;
the eval harness reads the same ``appointments`` table as ground truth, which
is how "hallucinated bookings" (the agent says it booked, nothing was stored)
are detected.
"""

from __future__ import annotations

import random
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from vap.store.db import Store

CLINIC_NAME = "Maple Grove Dental"
SLOT_MIN = 30

SERVICES: dict[str, int] = {  # service -> duration in minutes
    "cleaning": 60,
    "checkup": 30,
    "filling": 60,
    "whitening consultation": 30,
    "emergency visit": 30,
}

# weekday() -> list of (open, close) in HH:MM; Sunday closed.
HOURS: dict[int, list[tuple[str, str]]] = {
    0: [("09:00", "12:00"), ("13:00", "17:00")],
    1: [("09:00", "12:00"), ("13:00", "17:00")],
    2: [("09:00", "12:00"), ("13:00", "17:00")],
    3: [("09:00", "12:00"), ("13:00", "19:00")],  # late Thursdays
    4: [("09:00", "12:00"), ("13:00", "16:00")],
    5: [("09:00", "13:00")],
}

CLINIC_INFO = {
    "address": "Maple Grove Dental is at 214 Orchard Lane, Suite 3, Maple Grove.",
    "hours": (
        "Monday to Wednesday 9 to 5, Thursday 9 to 7, Friday 9 to 4, Saturday 9 to 1, "
        "closed Sunday. We close for lunch from 12 to 1 on weekdays."
    ),
    "insurance": (
        "We accept most PPO dental plans, including Delta Dental PPO, Cigna PPO and "
        "MetLife. We do not accept HMO plans. Self-pay patients get a 10 percent discount."
    ),
    "prices": (
        "A cleaning with exam is 140 dollars self-pay, a checkup is 75 dollars, "
        "a whitening consultation is free. Filling prices depend on the tooth and material."
    ),
    "parking": "There is free parking behind the building, entrance on Birch Street.",
    "cancellation": "Please give us 24 hours notice to cancel or reschedule.",
}


class BookingError(Exception):
    """A booking request that cannot be honoured; message is caller-safe."""


@dataclass(frozen=True)
class Clock:
    tz: ZoneInfo
    fake_today: date | None = None

    def now(self) -> datetime:
        real = datetime.now(self.tz).replace(tzinfo=None)
        if self.fake_today is None:
            return real
        # Pinned date for reproducible evals: fixed morning time.
        return datetime.combine(self.fake_today, datetime.min.time()).replace(hour=8)

    def today(self) -> date:
        return self.now().date()


def normalize_service(service: str) -> str:
    s = service.strip().lower()
    if s in SERVICES:
        return s
    aliases = {
        "clean": "cleaning",
        "hygiene": "cleaning",
        "check-up": "checkup",
        "check up": "checkup",
        "exam": "checkup",
        "examination": "checkup",
        "whitening": "whitening consultation",
        "emergency": "emergency visit",
        "toothache": "emergency visit",
        "cavity": "filling",
    }
    for k, v in aliases.items():
        if k in s:
            return v
    raise BookingError(f"Unknown service '{service}'. Options: {', '.join(SERVICES)}.")


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError as e:
        raise BookingError(f"Date must be YYYY-MM-DD, got '{value}'.") from e


def parse_time(value: str) -> tuple[int, int]:
    v = value.strip().lower().replace(".", "")
    for fmt in ("%H:%M", "%I:%M %p", "%I %p", "%I:%M%p", "%I%p"):
        try:
            t = datetime.strptime(v, fmt)
            return t.hour, t.minute
        except ValueError:
            continue
    raise BookingError(f"Time must look like 14:30, got '{value}'.")


def _open_slots(day: date) -> list[datetime]:
    slots = []
    for start, end in HOURS.get(day.weekday(), []):
        t = datetime.combine(day, datetime.strptime(start, "%H:%M").time())
        stop = datetime.combine(day, datetime.strptime(end, "%H:%M").time())
        while t < stop:
            slots.append(t)
            t += timedelta(minutes=SLOT_MIN)
    return slots


def _fits_hours(start: datetime, minutes: int) -> bool:
    end = start + timedelta(minutes=minutes)
    for open_s, close_s in HOURS.get(start.weekday(), []):
        o = datetime.combine(start.date(), datetime.strptime(open_s, "%H:%M").time())
        c = datetime.combine(start.date(), datetime.strptime(close_s, "%H:%M").time())
        if o <= start and end <= c:
            return True
    return False


class Clinic:
    def __init__(self, store: Store, clock: Clock):
        self.store = store
        self.clock = clock

    # -- queries -------------------------------------------------------------
    def _busy(self, day: date) -> list[tuple[datetime, datetime]]:
        with self.store.conn() as c:
            rows = c.execute(
                "SELECT service, starts_at FROM appointments "
                "WHERE status='booked' AND substr(starts_at,1,10)=?",
                (day.isoformat(),),
            ).fetchall()
        out = []
        for r in rows:
            s = datetime.fromisoformat(r["starts_at"])
            out.append((s, s + timedelta(minutes=SERVICES.get(r["service"], SLOT_MIN))))
        return out

    def _is_free(self, start: datetime, minutes: int) -> bool:
        end = start + timedelta(minutes=minutes)
        return all(end <= b0 or start >= b1 for b0, b1 in self._busy(start.date()))

    def available_slots(self, day: date, service: str, part_of_day: str = "any") -> list[str]:
        service = normalize_service(service)
        minutes = SERVICES[service]
        now = self.clock.now()
        out = []
        for s in _open_slots(day):
            if s <= now + timedelta(hours=1):
                continue
            if part_of_day == "morning" and s.hour >= 12:
                continue
            if part_of_day == "afternoon" and s.hour < 12:
                continue
            if _fits_hours(s, minutes) and self._is_free(s, minutes):
                out.append(s.strftime("%H:%M"))
        return out

    def check_availability(self, day: str, service: str, part_of_day: str = "any") -> dict:
        d = parse_date(day)
        if d < self.clock.today():
            raise BookingError("That date is in the past.")
        if d.weekday() not in HOURS:
            return {"date": d.isoformat(), "weekday": d.strftime("%A"), "open": False, "slots": []}
        slots = self.available_slots(d, service, part_of_day)
        return {
            "date": d.isoformat(),
            "weekday": d.strftime("%A"),
            "open": True,
            "service": normalize_service(service),
            "slots": slots[:6],
            "more_available": max(0, len(slots) - 6),
        }

    def book(
        self,
        patient: str,
        phone: str,
        service: str,
        day: str,
        at: str,
        call_id: str | None = None,
    ) -> dict:
        service = normalize_service(service)
        d = parse_date(day)
        hh, mm = parse_time(at)
        start = datetime.combine(d, datetime.min.time()).replace(hour=hh, minute=mm)
        minutes = SERVICES[service]
        digits = "".join(ch for ch in phone if ch.isdigit())
        if len(digits) < 7:
            raise BookingError("I need a valid phone number to book.")
        if not patient.strip():
            raise BookingError("I need the patient's name to book.")
        if start <= self.clock.now():
            raise BookingError("That time is in the past.")
        if mm % SLOT_MIN:
            raise BookingError("Appointments start on the hour or half hour.")
        if not _fits_hours(start, minutes):
            raise BookingError("The clinic is not open for that whole appointment.")
        if not self._is_free(start, minutes):
            raise BookingError("That time is already taken.")
        appt_id = "MG-" + uuid.uuid4().hex[:6].upper()
        with self.store.conn() as c:
            c.execute(
                "INSERT INTO appointments (id, patient, phone, service, starts_at, status, call_id,"
                " created_at) VALUES (?,?,?,?,?, 'booked', ?, ?)",
                (
                    appt_id,
                    patient.strip(),
                    digits,
                    service,
                    start.isoformat(),
                    call_id,
                    time.time(),
                ),
            )
        return {
            "confirmation": appt_id,
            "patient": patient.strip(),
            "service": service,
            "date": d.isoformat(),
            "weekday": d.strftime("%A"),
            "time": start.strftime("%H:%M"),
        }

    def find(self, phone: str) -> list[dict]:
        digits = "".join(ch for ch in phone if ch.isdigit())
        with self.store.conn() as c:
            rows = c.execute(
                "SELECT id, patient, service, starts_at FROM appointments "
                "WHERE status='booked' AND phone=? AND starts_at>=? ORDER BY starts_at",
                (digits, self.clock.now().isoformat()),
            ).fetchall()
        return [dict(r) for r in rows]

    def cancel(self, appointment_id: str, phone: str, call_id: str | None = None) -> dict:
        digits = "".join(ch for ch in phone if ch.isdigit())
        with self.store.conn() as c:
            row = c.execute(
                "SELECT id, phone, status FROM appointments WHERE id=?",
                (appointment_id.strip().upper(),),
            ).fetchone()
            if not row or row["phone"] != digits:
                raise BookingError("I couldn't find that appointment for this phone number.")
            if row["status"] != "booked":
                raise BookingError("That appointment is already cancelled.")
            c.execute("UPDATE appointments SET status='cancelled' WHERE id=?", (row["id"],))
        return {"cancelled": row["id"]}

    # -- seed data -----------------------------------------------------------
    def seed(self, days: int = 21, fill: float = 0.45, seed: int = 7) -> int:
        """Pre-fill the calendar with fictional patients so availability is realistic."""
        rng = random.Random(seed)
        names = ["A. Rivera", "J. Chen", "P. Okafor", "M. Novak", "S. Haddad", "L. Brooks"]
        n = 0
        start = self.clock.today()
        for i in range(days):
            d = start + timedelta(days=i)
            for s in _open_slots(d):
                if rng.random() > fill:
                    continue
                svc = rng.choice(list(SERVICES))
                if _fits_hours(s, SERVICES[svc]) and self._is_free(s, SERVICES[svc]):
                    with self.store.conn() as c:
                        c.execute(
                            "INSERT INTO appointments (id, patient, phone, service, starts_at,"
                            " status, call_id, created_at) VALUES (?,?,?,?,?, 'booked', NULL, ?)",
                            (
                                f"SEED-{d:%m%d}-{s:%H%M}",
                                rng.choice(names),
                                "5550000000",
                                svc,
                                s.isoformat(),
                                time.time(),
                            ),
                        )
                    n += 1
        return n
