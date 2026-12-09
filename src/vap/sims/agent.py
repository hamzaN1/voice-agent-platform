"""The employee, without audio: its compiled prompt and real tools, over text.

Text simulations exercise the same system prompt, the same tool runtime
(scheduler, messages, transfers) and the same database writes as a phone
call; only speech recognition and synthesis are skipped. That makes a suite
fast and cheap enough to run on every draft change. Voice-specific behaviour
(latency, barge-in) is what SIP mode is for.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from vap.config import Settings
from vap.employees.compiler import ToolSpec
from vap.llm import LLMNotConfigured
from vap.voice.tools import ENDING_TOOLS, ToolRuntime

MAX_TOOL_ROUNDS = 6


@dataclass
class ToolUse:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class AgentStep:
    content: list[Any]  # assistant content blocks, appended to history as-is
    text: str
    tool_uses: list[ToolUse] = field(default_factory=list)
    ttft_ms: float | None = None


class AgentLLM(Protocol):
    name: str

    async def step(self, system: str, messages: list[dict], tools: list[dict]) -> AgentStep: ...


def anthropic_tools(specs: list[ToolSpec]) -> list[dict]:
    return [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": {"type": "object", "properties": t.properties, "required": t.required},
        }
        for t in specs
    ]


class ClaudeAgentLLM:
    """Same model and effort the voice pipeline uses for Claude employees."""

    def __init__(self, settings: Settings, model: str):
        if not settings.anthropic_api_key:
            raise LLMNotConfigured("ANTHROPIC_API_KEY is not set")
        import anthropic

        self.client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = model
        self.name = f"anthropic:{model}"

    async def step(self, system: str, messages: list[dict], tools: list[dict]) -> AgentStep:
        started = time.perf_counter()
        first: float | None = None
        async with self.client.messages.stream(
            model=self.model,
            max_tokens=1024,
            system=system,
            messages=messages,
            tools=tools,
            output_config={"effort": "low"},
        ) as stream:
            async for event in stream:
                if first is None and event.type == "text":
                    first = time.perf_counter()
            msg = await stream.get_final_message()
        text = "".join(b.text for b in msg.content if b.type == "text")
        uses = [ToolUse(b.id, b.name, dict(b.input)) for b in msg.content if b.type == "tool_use"]
        ttft = ((first or time.perf_counter()) - started) * 1000
        return AgentStep(content=list(msg.content), text=text, tool_uses=uses, ttft_ms=ttft)


@dataclass
class AgentTurn:
    text: str
    ttft_ms: float | None
    total_ms: float


class TextAgent:
    def __init__(self, llm: AgentLLM, runtime: ToolRuntime, system: str, greeting: str):
        self.llm = llm
        self.runtime = runtime
        self.system = system
        self.tools = anthropic_tools(list(runtime.specs.values()))
        # The voice pipeline starts with the fixed greeting already said.
        self.messages: list[dict] = [
            {"role": "user", "content": "(The phone rings and you pick up.)"},
            {"role": "assistant", "content": greeting},
        ]

    async def respond(self, caller_text: str) -> AgentTurn:
        started = time.perf_counter()
        self.messages.append({"role": "user", "content": caller_text})
        said: list[str] = []
        ttft: float | None = None
        for _ in range(MAX_TOOL_ROUNDS):
            step_start = time.perf_counter()
            step = await self.llm.step(self.system, self.messages, self.tools)
            if ttft is None and step.text.strip():
                # Time until the first words: earlier tool rounds plus this step's first token.
                within = step.ttft_ms
                if within is None:
                    within = (time.perf_counter() - step_start) * 1000
                ttft = (step_start - started) * 1000 + within
            if step.text.strip():
                said.append(step.text.strip())
            self.messages.append({"role": "assistant", "content": step.content})
            if not step.tool_uses:
                break
            results = []
            ended = False
            for use in step.tool_uses:
                result = await self.runtime.call(use.name, use.input)
                results.append(
                    {"type": "tool_result", "tool_use_id": use.id, "content": json.dumps(result)}
                )
                ended = ended or (use.name in ENDING_TOOLS and "error" not in result)
            self.messages.append({"role": "user", "content": results})
            if ended:  # like the voice pipeline: no model turn after hanging up/transferring
                break
        return AgentTurn(" ".join(said), ttft, (time.perf_counter() - started) * 1000)
