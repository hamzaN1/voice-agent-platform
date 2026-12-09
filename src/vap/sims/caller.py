"""The simulated caller: a fixed script, or Claude playing the scenario's persona."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, Field

from vap.llm import StructuredLLM
from vap.sims.scenario import Scenario


class Caller(Protocol):
    async def next(self, agent_said: str) -> str | None:
        """What the caller says next, or None to hang up."""
        ...


class ScriptedCaller:
    """Deterministic: says its lines in order whatever the employee says, then hangs up."""

    def __init__(self, scenario: Scenario):
        self.lines = list(scenario.script)

    async def next(self, agent_said: str) -> str | None:
        return self.lines.pop(0) if self.lines else None


class CallerTurn(BaseModel):
    say: str = Field(description="Exactly what you say next, as spoken words. Empty if hanging up.")
    hang_up: bool = Field(description="True once your goal is met, or clearly can't be.")


SYSTEM = """You are role-playing a person phoning a business, to test its AI phone agent.
Stay in character. Speak like a real caller on the phone: short, natural sentences,
one thing at a time. Only give personal details when asked. Never mention that this
is a test or a simulation. Hang up (hang_up: true, say: "") once your goal is met,
once the agent has clearly said it can't help, or if the conversation goes in circles."""


class LLMCaller:
    def __init__(self, scenario: Scenario, llm: StructuredLLM, max_turns: int = 14):
        self.s = scenario
        self.llm = llm
        self.history: list[tuple[str, str]] = []
        self.max_turns = max_turns

    def _prompt(self) -> str:
        f = self.s.facts
        extra = "".join(f"\n- {k}: {v}" for k, v in f.extra.items())
        hints = "".join(f"\n- {line}" for line in self.s.script)
        convo = "\n".join(f"{who}: {text}" for who, text in self.history)
        return (
            f"Who you are: {self.s.persona}\n"
            f"Your goal: {self.s.goal}\n"
            "Your details (give them only when asked):\n"
            f"- name: {f.name}\n- phone: {f.phone}{extra}\n"
            + (f"Things you might say:{hints}\n" if hints else "")
            + f"\nThe call so far:\n{convo}\n\nWhat do you say next?"
        )

    async def next(self, agent_said: str) -> str | None:
        self.history.append(("Agent", agent_said))
        if len([1 for who, _ in self.history if who == "You"]) >= self.max_turns:
            return None
        turn = await self.llm.parse(
            system=SYSTEM, prompt=self._prompt(), schema=CallerTurn, max_tokens=2000
        )
        if turn.hang_up or not turn.say.strip():
            return None
        self.history.append(("You", turn.say.strip()))
        return turn.say.strip()
