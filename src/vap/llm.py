"""Structured LLM calls for offline work (profile extraction, call analysis, simulations).

The voice pipeline uses Pipecat's services; this is the plain request/response
side. Claude by default, through the official SDK with structured outputs.
Tests substitute a fake implementing `StructuredLLM`.
"""

from __future__ import annotations

from typing import Protocol, TypeVar

from pydantic import BaseModel

from vap.config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)


class LLMNotConfigured(RuntimeError):
    pass


class StructuredLLM(Protocol):
    name: str

    async def parse(
        self, *, system: str, prompt: str, schema: type[T], max_tokens: int = 8000
    ) -> T: ...


class ClaudeLLM:
    def __init__(self, settings: Settings):
        if not settings.anthropic_api_key:
            raise LLMNotConfigured("ANTHROPIC_API_KEY is not set")
        import anthropic

        self.client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = settings.analysis_model
        self.name = f"anthropic:{self.model}"

    async def parse(
        self, *, system: str, prompt: str, schema: type[T], max_tokens: int = 8000
    ) -> T:
        # Streaming: long structured outputs can outlast a plain request's timeout.
        async with self.client.messages.stream(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_format=schema,
        ) as stream:
            message = await stream.get_final_message()
        if message.stop_reason == "refusal":
            raise RuntimeError("The model declined this request")
        if message.stop_reason == "max_tokens":
            raise RuntimeError("The model's answer was cut off (max_tokens)")
        parsed = message.parsed_output
        if parsed is None:
            raise RuntimeError("The model returned no structured output")
        return parsed


_override: StructuredLLM | None = None


def set_llm(llm: StructuredLLM | None) -> None:
    """Tests: route all structured calls to a fake."""
    global _override
    _override = llm


def get_llm(settings: Settings | None = None) -> StructuredLLM:
    if _override is not None:
        return _override
    return ClaudeLLM(settings or get_settings())
