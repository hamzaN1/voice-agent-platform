"""Generic built-in scheduler, driven by a workspace's business profile.

Slots are on a fixed grid (``booking.slot_minutes``) inside opening hours.
``booking.capacity`` appointments may overlap (chairs, stylists, tables).
All times are business-local; stored as timestamptz.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from vap.employees.profile import WEEKDAYS, BusinessProfile, Service
from vap.models import Appointment

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I: read aloud safely


class BookingError(Exception):
    """A request that can't be honoured; the message is safe to say to a caller."""


@dataclass(frozen=True)
class Clock:
    tz: ZoneInfo
    fixed_now: datetime | None = None  # naive local time, for deterministic tests/evals

    def now(self) -> datetime:
        """Business-local, naive."""
        if self.fixed_now is not None:
            return self.fixed_now
        return datetime.now(self.tz).replace(tzinfo=None, microsecond=0)


def digits(phone: str) -> str:
    return "".join(ch for ch in phone or "" if ch.isdigit())


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError as e:
        raise BookingError(f"Dates must look like 2026-03-14, got '{value}'.") from e


def parse_time(value: str) -> tuple[int, int]:
    v = (value or "").strip().lower().replace(".", "")
    for fmt in ("%H:%M", "%I:%M %p", "%I %p", "%I:%M%p", "%I%p"):
        try:
            t = datetime.strptime(v, fmt)
            return t.hour, t.minute
        except ValueError:
            continue
    raise BookingError(f"Times must look like 14:30, got '{value}'.")


def _hm(s: str) -> tuple[int, int]:
    h, m = s.split(":")
    return int(h), int(m)


class Scheduler:
    def __init__(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        profile: BusinessProfile,
        clock: Clock,
        allowed_services: list[str] | None = None,
    ):
        self.s = session
        self.workspace_id = workspace_id
        self.profile = profile
        self.clock = clock
        self.allowed = allowed_services or None
        self.rules = profile.booking

    # -- helpers -------------------------------------------------------------
    def service(self, name: str) -> Service:
        svc = self.profile.find_service(name or "")
        if not svc or (self.allowed and svc.name not in self.allowed):
            options = [
                s.name
                for s in self.profile.bookable_services()
                if not self.allowed or s.name in self.allowed
            ]
            raise BookingError(f"Unknown service '{name}'. Options: {', '.join(options)}.")
        return svc

    def _aware(self, local: datetime) -> datetime:
        return local.replace(tzinfo=self.clock.tz)

    def _intervals(self, day: date) -> list[tuple[datetime, datetime]]:
        out = []
        for iv in self.profile.hours.get(WEEKDAYS[day.weekday()], []):
            o, c = _hm(iv.opens), _hm(iv.closes)
            out.append(
                (
                    datetime.combine(day, datetime.min.time()).replace(hour=o[0], minute=o[1]),
                    datetime.combine(day, datetime.min.time()).replace(hour=c[0], minute=c[1]),
                )
            )
        return out

    def _fits_hours(self, start: datetime, minutes: int) -> bool:
        end = start + timedelta(minutes=minutes)
        return any(o <= start and end <= c for o, c in self._intervals(start.date()))

    async def _booked(self, day: date) -> list[tuple[datetime, datetime]]:
        lo = self._aware(datetime.combine(day, datetime.min.time()))
        hi = lo + timedelta(days=1)
        rows = await self.s.execute(
            select(Appointment.starts_at, Appointment.ends_at).where(
                and_(
                    Appointment.workspace_id == self.workspace_id,
                    Appointment.status == "booked",
                    Appointment.starts_at < hi,
                    Appointment.ends_at > lo,
                )
            )
        )
        tz = self.clock.tz
        return [
            (a.astimezone(tz).replace(tzinfo=None), b.astimezone(tz).replace(tzinfo=None))
            for a, b in rows.all()
        ]

    @staticmethod
    def _free(start: datetime, minutes: int, busy, capacity: int) -> bool:
        end = start + timedelta(minutes=minutes)
        overlapping = sum(1 for b0, b1 in busy if start < b1 and b0 < end)
        return overlapping < capacity

    def _check_window(self, start: datetime) -> None:
        now = self.clock.now()
        if start < now + timedelta(minutes=self.rules.min_notice_minutes):
            if start <= now:
                raise BookingError("That time has already passed.")
            raise BookingError("That's too soon to book; please pick a later time.")
        if start.date() > now.date() + timedelta(days=self.rules.max_days_ahead):
            raise BookingError(f"We only book up to {self.rules.max_days_ahead} days ahead.")

    # -- tool operations -------------------------------------------------------
    async def availability(self, day: str, service: str, part_of_day: str = "any") -> dict:
        d = parse_date(day)
        svc = self.service(service)
        now = self.clock.now()
        if d < now.date():
            raise BookingError("That date is in the past.")
        weekday = d.strftime("%A")
        intervals = self._intervals(d)
        if not intervals:
            return {"date": d.isoformat(), "weekday": weekday, "open": False, "slots": []}
        busy = await self._booked(d)
        step = timedelta(minutes=self.rules.slot_minutes)
        slots = []
        for o, c in intervals:
            t = o
            while t < c:
                ok_part = (
                    part_of_day in ("", "any", None)
                    or (part_of_day == "morning" and t.hour < 12)
                    or (part_of_day == "afternoon" and 12 <= t.hour < 17)
                    or (part_of_day == "evening" and t.hour >= 17)
                )
                if (
                    ok_part
                    and t >= now + timedelta(minutes=self.rules.min_notice_minutes)
                    and self._fits_hours(t, svc.duration_min)
                    and self._free(t, svc.duration_min, busy, self.rules.capacity)
                ):
                    slots.append(t.strftime("%H:%M"))
                t += step
        return {
            "date": d.isoformat(),
            "weekday": weekday,
            "open": True,
            "service": svc.name,
            "slots": slots[:6],
            "more_available": max(0, len(slots) - 6),
        }

    async def book(
        self,
        *,
        name: str,
        phone: str,
        service: str,
        day: str,
        at: str,
        notes: str | None = None,
        conversation_id: uuid.UUID | None = None,
        employee_id: uuid.UUID | None = None,
        contact_id: uuid.UUID | None = None,
    ) -> dict:
        svc = self.service(service)
        d = parse_date(day)
        hh, mm = parse_time(at)
        start = datetime.combine(d, datetime.min.time()).replace(hour=hh, minute=mm)
        num = digits(phone)
        if len(num) < 7:
            raise BookingError("I need a valid phone number to book.")
        if not (name or "").strip():
            raise BookingError("I need the name for the booking.")
        self._check_window(start)
        first_open = self._intervals(d)
        if not first_open:
            raise BookingError(f"We're closed on {d.strftime('%A')}s.")
        offset = int((start - first_open[0][0]).total_seconds() // 60)
        if offset % self.rules.slot_minutes:
            raise BookingError(
                f"Appointments start every {self.rules.slot_minutes} minutes; "
                "please pick one of the available times."
            )
        if not self._fits_hours(start, svc.duration_min):
            raise BookingError("We're not open for that whole appointment.")
        # Serialize bookings per workspace and day so two calls can't double-book.
        await self.s.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
            {"k": f"{self.workspace_id}:{d.isoformat()}"},
        )
        if not self._free(start, svc.duration_min, await self._booked(d), self.rules.capacity):
            raise BookingError("Sorry, that time was just taken.")
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        appt = Appointment(
            workspace_id=self.workspace_id,
            contact_id=contact_id,
            service=svc.name,
            name=name.strip(),
            phone=num,
            starts_at=self._aware(start),
            ends_at=self._aware(start + timedelta(minutes=svc.duration_min)),
            status="booked",
            confirmation_code=code,
            notes=notes,
            conversation_id=conversation_id,
            employee_id=employee_id,
        )
        self.s.add(appt)
        await self.s.flush()
        return {
            "confirmation_code": code,
            "name": appt.name,
            "service": svc.name,
            "date": d.isoformat(),
            "weekday": d.strftime("%A"),
            "time": start.strftime("%H:%M"),
            "duration_min": svc.duration_min,
        }

    async def find(self, phone: str) -> list[dict]:
        now = self._aware(self.clock.now())
        rows = await self.s.execute(
            select(Appointment)
            .where(
                Appointment.workspace_id == self.workspace_id,
                Appointment.status == "booked",
                Appointment.phone == digits(phone),
                Appointment.starts_at >= now,
            )
            .order_by(Appointment.starts_at)
            .limit(10)
        )
        tz = self.clock.tz
        return [
            {
                "confirmation_code": a.confirmation_code,
                "name": a.name,
                "service": a.service,
                "date": a.starts_at.astimezone(tz).date().isoformat(),
                "time": a.starts_at.astimezone(tz).strftime("%H:%M"),
            }
            for a in rows.scalars()
        ]

    async def cancel(self, code: str, phone: str) -> dict:
        row = (
            await self.s.execute(
                select(Appointment).where(
                    Appointment.workspace_id == self.workspace_id,
                    Appointment.confirmation_code == (code or "").strip().upper().replace(" ", ""),
                )
            )
        ).scalar_one_or_none()
        if not row or row.phone != digits(phone):
            raise BookingError("I couldn't find that appointment for this phone number.")
        if row.status != "booked":
            raise BookingError("That appointment is already cancelled.")
        row.status = "cancelled"
        await self.s.flush()
        return {"cancelled": row.confirmation_code, "service": row.service}
