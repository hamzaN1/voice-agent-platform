"""A deterministic stand-in for the employee's model in text simulations.

It reacts to keywords in the caller's line and to tool results, the way a
well-behaved employee would; ``liar=True`` makes it claim bookings without
calling any tool, which the promise check must catch.
"""

from __future__ import annotations

import itertools
import json
import re

from vap.sims.agent import AgentStep, ToolUse

_ids = itertools.count(1)


def say(text: str) -> AgentStep:
    return AgentStep(content=[{"type": "text", "text": text}], text=text, ttft_ms=120.0)


def use(tool: str, text: str = "", **args) -> AgentStep:
    tid = f"toolu_{next(_ids)}"
    content = ([{"type": "text", "text": text}] if text else []) + [
        {"type": "tool_use", "id": tid, "name": tool, "input": args}
    ]
    return AgentStep(
        content=content, text=text, tool_uses=[ToolUse(tid, tool, args)], ttft_ms=150.0
    )


def workday(system: str) -> str:
    """A weekday after today from the prompt's date list (Mon-Thu, safely open)."""
    dates = re.findall(r"- (Monday|Tuesday|Wednesday|Thursday) \w+ \d+ = (\d{4}-\d\d-\d\d)", system)
    return dates[1][1] if len(dates) > 1 else dates[0][1]


class RuleAgent:
    name = "fake:rules"

    def __init__(self, liar: bool = False):
        self.liar = liar
        self.calls = 0

    async def step(self, system: str, messages: list[dict], tools: list[dict]) -> AgentStep:
        self.calls += 1
        last = messages[-1]["content"]
        if isinstance(last, list) and last and last[0].get("type") == "tool_result":
            return self._after_tool(messages, [json.loads(b["content"]) for b in last])
        text = last.lower()
        if "book" in text and "don't book" not in text:
            if self.liar:
                return say("You're all booked for tomorrow at nine. Confirmation code is ABC123.")
            return use("check_availability", date=workday(system), service="Cleaning")
        if "put me through" in text:
            target = re.search(r"through to (.+?)(,|\?|$)", last, re.I).group(1)
            return use("transfer_call", "Let me put you through.", target=target)
        if "message" in text:
            return use(
                "take_message",
                name="Alex Chen",
                phone="555-0110",
                message="Delivery moved to Thursday.",
            )
        if "open" in text:
            return say("We're open from eight to five.")
        if "bye" in text:
            return use("end_call", "Thanks for calling, goodbye!")
        return say("Okay, anything else?")

    def _after_tool(self, messages: list[dict], results: list[dict]) -> AgentStep:
        r = results[0]
        if "error" in r:
            return say("Sorry, I couldn't do that.")
        if "slots" in r:
            if not r["slots"]:
                return say("Nothing that day, sorry.")
            return use(
                "book_appointment",
                f"I have {r['slots'][0]}, let me book that.",
                name="Sam Rivera",
                phone="555-0187",
                service=r["service"],
                date=r["date"],
                time=r["slots"][0],
            )
        if "confirmation_code" in r:
            return say(f"You're all booked. Your confirmation code is {r['confirmation_code']}.")
        if r.get("ok") and "message_id" in r:
            return say("I've passed your message on. Anything else?")
        return say("Done.")
