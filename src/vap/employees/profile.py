"""The business profile: facts every employee of a workspace knows."""

from __future__ import annotations

import itertools
import re

from pydantic import BaseModel, Field, field_validator, model_validator

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAY_NAMES = {
    "mon": "Monday",
    "tue": "Tuesday",
    "wed": "Wednesday",
    "thu": "Thursday",
    "fri": "Friday",
    "sat": "Saturday",
    "sun": "Sunday",
}
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class Interval(BaseModel):
    opens: str = Field(examples=["09:00"])
    closes: str = Field(examples=["17:00"])

    @field_validator("opens", "closes")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        if not _HHMM.match(v):
            raise ValueError("Use 24-hour HH:MM")
        return v

    @model_validator(mode="after")
    def _order(self) -> Interval:
        if self.closes <= self.opens:
            raise ValueError("Closing time must be after opening time")
        return self


class Service(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    duration_min: int = Field(default=30, ge=5, le=480)
    price: str | None = Field(
        default=None, max_length=80, description="Free text: '$140', 'from $90'"
    )
    description: str | None = Field(default=None, max_length=500)
    bookable: bool = True


class Policy(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=2000)


class Faq(BaseModel):
    question: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1, max_length=2000)


class BookingRules(BaseModel):
    slot_minutes: int = Field(default=30, ge=5, le=120)
    min_notice_minutes: int = Field(default=60, ge=0, le=7 * 24 * 60)
    max_days_ahead: int = Field(default=60, ge=1, le=365)
    # How many appointments can overlap (chairs, stylists, technicians).
    capacity: int = Field(default=1, ge=1, le=50)


class BusinessProfile(BaseModel):
    description: str = Field(default="", max_length=2000)
    address: str = Field(default="", max_length=300)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=200)
    website: str = Field(default="", max_length=300)
    hours: dict[str, list[Interval]] = Field(default_factory=dict)
    services: list[Service] = Field(default_factory=list, max_length=100)
    policies: list[Policy] = Field(default_factory=list, max_length=50)
    faqs: list[Faq] = Field(default_factory=list, max_length=200)
    booking: BookingRules = Field(default_factory=BookingRules)

    @field_validator("hours")
    @classmethod
    def _days(cls, v: dict[str, list[Interval]]) -> dict[str, list[Interval]]:
        bad = set(v) - set(WEEKDAYS)
        if bad:
            raise ValueError(f"Unknown weekday keys: {sorted(bad)}")
        for day, intervals in v.items():
            ordered = sorted(intervals, key=lambda i: i.opens)
            for a, b in itertools.pairwise(ordered):
                if b.opens < a.closes:
                    raise ValueError(f"Overlapping hours on {day}")
            v[day] = ordered
        return {d: v[d] for d in WEEKDAYS if d in v}

    @field_validator("services")
    @classmethod
    def _unique_services(cls, v: list[Service]) -> list[Service]:
        names = [s.name.strip().lower() for s in v]
        if len(names) != len(set(names)):
            raise ValueError("Service names must be unique")
        return v

    def bookable_services(self) -> list[Service]:
        return [s for s in self.services if s.bookable]

    def find_service(self, name: str) -> Service | None:
        """Exact, then case-insensitive, then substring match (callers paraphrase)."""
        wanted = name.strip().lower()
        services = self.bookable_services()
        for s in services:
            if s.name.lower() == wanted:
                return s
        hits = [s for s in services if wanted in s.name.lower() or s.name.lower() in wanted]
        return hits[0] if len(hits) == 1 else None

    def hours_sentence(self) -> str:
        if not self.hours:
            return "Opening hours have not been set."
        parts = []
        for day in WEEKDAYS:
            ivs = self.hours.get(day)
            if not ivs:
                parts.append(f"{WEEKDAY_NAMES[day]}: closed")
            else:
                parts.append(
                    f"{WEEKDAY_NAMES[day]}: " + ", ".join(f"{i.opens}-{i.closes}" for i in ivs)
                )
        return "; ".join(parts)
