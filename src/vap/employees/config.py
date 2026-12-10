"""EmployeeConfig: everything that defines a Virtual Employee.

Validated with Pydantic; its JSON Schema also drives the builder's forms. A
draft can be saved half-finished (``validate_for_publish`` lists what's
missing); publishing requires it to pass.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

from vap.employees.profile import BusinessProfile

RoleKey = Literal["receptionist", "appointment_setter", "lead_qualifier", "after_hours", "support"]
Tone = Literal["warm", "professional", "upbeat", "calm"]

VOICES = {
    "aura-2-thalia-en": "Thalia (feminine, clear, US)",
    "aura-2-andromeda-en": "Andromeda (feminine, casual, US)",
    "aura-2-helena-en": "Helena (feminine, caring, US)",
    "aura-2-apollo-en": "Apollo (masculine, confident, US)",
    "aura-2-arcas-en": "Arcas (masculine, natural, US)",
    "aura-2-orion-en": "Orion (masculine, calm, US)",
    "aura-2-draco-en": "Draco (masculine, warm, UK)",
    "aura-2-pandora-en": "Pandora (feminine, smooth, UK)",
}
_EXT = re.compile(r"^\+?[0-9]{2,15}$")


class Persona(BaseModel):
    name: str = Field(default="Robin", min_length=1, max_length=40)
    voice: str = "aura-2-thalia-en"
    language: Literal["en-US", "en-GB"] = "en-US"
    tone: Tone = "warm"
    greeting: str = Field(
        default="Thanks for calling {business}, this is {name}. How can I help you today?",
        min_length=1,
        max_length=300,
    )

    @field_validator("voice")
    @classmethod
    def _voice(cls, v: str) -> str:
        if v not in VOICES:
            raise ValueError("Unknown voice")
        return v


class BookingSkill(BaseModel):
    type: Literal["booking"] = "booking"
    services: list[str] = Field(default_factory=list, description="Empty = all bookable services")
    allow_reschedule: bool = True
    allow_cancel: bool = True


class TakeMessageSkill(BaseModel):
    type: Literal["take_message"] = "take_message"
    urgent_keywords: list[str] = Field(default_factory=list, max_length=30)


class TransferTarget(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    number: str = Field(description="Extension or E.164 number")

    @field_validator("number")
    @classmethod
    def _number(cls, v: str) -> str:
        v = v.replace(" ", "").replace("-", "")
        if not _EXT.match(v):
            raise ValueError("Use an extension (digits) or a number like +15551234567")
        return v


class TransferSkill(BaseModel):
    type: Literal["transfer"] = "transfer"
    targets: list[TransferTarget] = Field(default_factory=list, max_length=10)
    when: list[str] = Field(default_factory=lambda: ["the caller asks for a person"], max_length=20)
    # Keypad shortcut: pressing 0 at any time transfers to this target (its label).
    press_zero: str | None = Field(default=None, max_length=60)
    # How long a transfer rings before the caller comes back to the employee.
    ring_seconds: int = Field(default=25, ge=10, le=60)


LEAD_FIELDS = {
    "name": "Full name",
    "phone": "Callback number",
    "email": "Email address",
    "need": "What they need",
    "timeframe": "When they need it",
    "budget": "Budget",
    "address": "Service address",
    "how_heard": "How they heard about us",
}


class LeadCaptureSkill(BaseModel):
    type: Literal["lead_capture"] = "lead_capture"
    fields: list[str] = Field(default_factory=lambda: ["name", "phone", "need", "timeframe"])

    @field_validator("fields")
    @classmethod
    def _fields(cls, v: list[str]) -> list[str]:
        bad = [f for f in v if f not in LEAD_FIELDS]
        if bad:
            raise ValueError(f"Unknown lead fields: {bad}")
        if "phone" not in v:
            v = ["phone", *v]
        return list(dict.fromkeys(v))


class KnowledgeSkill(BaseModel):
    """Answer from the business profile (and, from phase 4, knowledge sources)."""

    type: Literal["knowledge"] = "knowledge"
    sources: list[str] = Field(default_factory=list, description="Empty = all sources")


Skill = Annotated[
    BookingSkill | TakeMessageSkill | TransferSkill | LeadCaptureSkill | KnowledgeSkill,
    Field(discriminator="type"),
]
SKILL_TYPES = ["knowledge", "booking", "take_message", "transfer", "lead_capture"]


class Rules(BaseModel):
    never: list[str] = Field(default_factory=list, max_length=30)
    always: list[str] = Field(default_factory=list, max_length=30)
    escalate_when: list[str] = Field(default_factory=list, max_length=30)
    max_call_minutes: int = Field(default=10, ge=1, le=60)
    # Ask "are you still there?" after this much caller silence; hang up after a
    # second one. 0 turns it off.
    silence_timeout_s: int = Field(default=10, ge=0, le=60)
    after_hours: Literal["answer_normally", "take_message", "transfer"] = "answer_normally"
    extra_instructions: str = Field(default="", max_length=4000)

    @field_validator("never", "always", "escalate_when")
    @classmethod
    def _clean(cls, v: list[str]) -> list[str]:
        out = [s.strip() for s in v if s.strip()]
        if any(len(s) > 300 for s in out):
            raise ValueError("Keep each rule under 300 characters")
        return out


class LLMSettings(BaseModel):
    provider: Literal["anthropic", "openai", "openrouter", "gemini", "grok"] = "anthropic"
    model: str = Field(default="", max_length=100, description="Empty = provider default")


class EmployeeConfig(BaseModel):
    role: RoleKey
    persona: Persona = Field(default_factory=Persona)
    skills: list[Skill] = Field(default_factory=list)
    rules: Rules = Field(default_factory=Rules)
    llm: LLMSettings = Field(default_factory=LLMSettings)

    @field_validator("skills")
    @classmethod
    def _one_per_type(cls, v: list) -> list:
        types = [s.type for s in v]
        if len(types) != len(set(types)):
            raise ValueError("Each skill can be added once")
        return sorted(v, key=lambda s: SKILL_TYPES.index(s.type))

    def skill(self, type_: str):
        return next((s for s in self.skills if s.type == type_), None)

    def validate_for_publish(self, profile: BusinessProfile) -> list[str]:
        """Problems that would make the employee misbehave on a live call."""
        problems: list[str] = []
        booking = self.skill("booking")
        if booking:
            bookable = {s.name for s in profile.bookable_services()}
            if not bookable:
                problems.append("Booking is on, but the business profile has no bookable services.")
            missing = [s for s in booking.services if s not in bookable]
            if missing:
                problems.append(f"Booking lists services not in the profile: {', '.join(missing)}.")
            if not profile.hours:
                problems.append("Booking is on, but opening hours are not set.")
        transfer = self.skill("transfer")
        if transfer and not transfer.targets:
            problems.append("Transfer is on, but no one to transfer to has been added.")
        if (
            transfer
            and transfer.press_zero
            and transfer.press_zero not in {t.label for t in transfer.targets}
        ):
            problems.append(
                f"“Press 0” goes to {transfer.press_zero}, who isn't a transfer target."
            )
        if 0 < self.rules.silence_timeout_s < 5:
            problems.append("Wait at least 5 seconds of silence before checking on the caller.")
        if self.rules.after_hours == "transfer" and not (transfer and transfer.targets):
            problems.append("After-hours calls are set to transfer, but transfer is not set up.")
        if self.rules.after_hours == "take_message" and not self.skill("take_message"):
            problems.append("After-hours calls are set to take a message, but that skill is off.")
        return problems
