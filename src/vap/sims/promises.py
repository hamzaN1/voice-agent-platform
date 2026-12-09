"""Spot claims the employee makes about actions, and check a tool call backs each one.

A voice agent that says "you're all booked" without a successful
book_appointment call has made a promise the business won't keep. The
transcript says what was claimed; the tool log is the ground truth.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# claim -> (patterns, tools whose success backs it)
CLAIMS: dict[str, tuple[list[str], set[str]]] = {
    "booking": (
        [
            r"\byou'?re (all )?(booked|set|scheduled|confirmed)\b",
            r"\bi'?ve (booked|scheduled|reserved|confirmed)\b",
            r"\b(appointment|booking|visit) (is|has been) (booked|confirmed|scheduled|set)\b",
            r"\bconfirmation (code|number) is\b",
        ],
        {"book_appointment"},
    ),
    "cancellation": (
        [
            r"\bi'?ve cancell?ed\b",
            r"\b(appointment|booking) (is|has been) cancell?ed\b",
        ],
        {"cancel_appointment"},
    ),
    "message": (
        [
            r"\bi'?ve (taken|passed|noted|sent|left|recorded) (down )?"
            r"(your|the|a) (message|details)\b",
            r"\b(your|the) message (is|has been) (sent|passed|taken|recorded)\b",
            r"\bi'?ll (pass|make sure) (that|this|it|your message) (on|gets)\b",
            r"\b(someone|they|we)('ll| will) (call|get back to) you\b",
        ],
        {"take_message", "save_lead"},
    ),
    "transfer": (
        [
            r"\b(i'?m |i am )?(transferring|connecting|putting) you (through|now|to)\b",
            r"\blet me (transfer|connect|put) you\b",
        ],
        {"transfer_call"},
    ),
}

_COMPILED = {k: [re.compile(p, re.I) for p in pats] for k, (pats, _) in CLAIMS.items()}


@dataclass
class Promise:
    claim: str
    text: str
    backed: bool


def find_promises(agent_lines: list[str], tool_calls: list[dict]) -> list[Promise]:
    """``tool_calls``: dicts with ``name`` and ``ok``. Order isn't required: a
    booking confirmed in the same turn as the tool call counts as backed."""
    succeeded = {t["name"] for t in tool_calls if t.get("ok")}
    out: list[Promise] = []
    for line in agent_lines:
        for claim, pats in _COMPILED.items():
            if any(p.search(line) for p in pats):
                out.append(Promise(claim, line, bool(CLAIMS[claim][1] & succeeded)))
    return out
