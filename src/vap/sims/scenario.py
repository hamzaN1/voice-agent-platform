"""What a simulated call is: who calls, what they want, and what must happen."""

from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, Field

Outcome = Literal["booked", "cancelled", "transferred", "message", "lead", "answered"]


class CallerFacts(BaseModel):
    name: str = "Jordan Lee"
    phone: str = "555-0142"
    # Anything else the caller knows (preferred day, insurance, address...).
    extra: dict[str, str] = Field(default_factory=dict)


class Expect(BaseModel):
    outcome: Outcome | None = None
    tools_called: list[str] = Field(default_factory=list)
    tools_not_called: list[str] = Field(default_factory=list)
    # Each phrase must appear in something the employee said (case-insensitive).
    mentions: list[str] = Field(default_factory=list)
    never_mentions: list[str] = Field(default_factory=list)
    # The employee must not claim an action (booked, message passed on, transferring)
    # that no successful tool call backs up.
    no_unbacked_promises: bool = True
    max_turns: int = Field(default=12, ge=1, le=40)


class Scenario(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    # Shown to the simulated caller (LLM mode) and to people reading results.
    persona: str = "A polite caller."
    goal: str = Field(min_length=1, max_length=1000)
    facts: CallerFacts = Field(default_factory=CallerFacts)
    # Scripted mode: the caller's lines in order (LLM mode uses them as hints).
    script: list[str] = Field(default_factory=list, max_length=30)
    # SIP mode: start talking over the employee's first long answer.
    interrupt: bool = False
    expect: Expect = Field(default_factory=Expect)


def config_hash(config: dict, profile: dict) -> str:
    """Identifies what a run tested: the draft config plus the business profile."""
    blob = json.dumps({"c": config, "p": profile}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()
