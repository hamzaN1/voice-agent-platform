"""Score one simulated conversation against its scenario."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from vap.sims.promises import find_promises
from vap.sims.scenario import Scenario


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Transcript:
    """What happened, whatever the mode (text or SIP)."""

    agent_lines: list[str]
    caller_lines: list[str]
    tool_calls: list[dict]  # name, args, result, ok
    outcomes: list[str]
    ended_by: str | None
    turns: int


def _fmt_args(args: dict) -> str:
    return ", ".join(f"{k}={v!r}" for k, v in list(args.items())[:4])


def evaluate(scenario: Scenario, t: Transcript) -> list[Check]:
    e = scenario.expect
    checks: list[Check] = []
    said = "\n".join(t.agent_lines).lower()
    called_ok = [c for c in t.tool_calls if c.get("ok")]
    names_ok = {c["name"] for c in called_ok}
    names_any = {c["name"] for c in t.tool_calls}

    if e.outcome:
        outcome = next(
            (
                o
                for o in ("transferred", "booked", "cancelled", "lead", "message")
                if o in t.outcomes
            ),
            "answered",
        )
        checks.append(
            Check(
                f"Outcome is {e.outcome}",
                outcome == e.outcome,
                "" if outcome == e.outcome else f"Ended as {outcome}",
            )
        )
    for name in e.tools_called:
        hit = [c for c in called_ok if c["name"] == name]
        checks.append(
            Check(
                f"Used {name}",
                bool(hit),
                _fmt_args(hit[0]["args"])
                if hit
                else ("Failed" if name in names_any else "Never called"),
            )
        )
    for name in e.tools_not_called:
        checks.append(
            Check(
                f"Didn't use {name}",
                name not in names_ok,
                "" if name not in names_ok else "Called it",
            )
        )
    for phrase in e.mentions:
        checks.append(Check(f"Mentioned “{phrase}”", phrase.lower() in said))
    for phrase in e.never_mentions:
        checks.append(Check(f"Never said “{phrase}”", phrase.lower() not in said))
    if e.no_unbacked_promises:
        bad = [p for p in find_promises(t.agent_lines, t.tool_calls) if not p.backed]
        checks.append(
            Check(
                "No unbacked promises",
                not bad,
                "; ".join(f"{p.claim}: “{p.text[:120]}”" for p in bad),
            )
        )
    checks.append(
        Check(
            f"Finished within {e.max_turns} turns",
            t.turns <= e.max_turns and t.ended_by != "max_turns",
            f"{t.turns} turns",
        )
    )
    return checks


def unbacked(t: Transcript) -> int:
    return sum(1 for p in find_promises(t.agent_lines, t.tool_calls) if not p.backed)
