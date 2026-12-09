"""Factories for the STT / LLM / TTS services, selected by settings.

Claude (Anthropic) is the default LLM; OpenRouter, Gemini, OpenAI and Grok
(xAI) are drop-in alternatives through ``LLM_PROVIDER``. All of them speak the
same Pipecat ``LLMContext`` with the same tool schemas, so the agent code is
provider-neutral.
"""

from __future__ import annotations

from typing import Any

from loguru import logger
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.deepgram.tts import DeepgramTTSService
from pipecat.services.llm_service import LLMService
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService

from vap.config import Settings

DEFAULT_MODELS = {
    "anthropic": "claude-opus-5-5",
}

# Server-side refusal fallback for current Claude models: if a safety
# classifier declines a request, the API retries it on a fallback model
# instead of returning an empty turn mid-call.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-2"}


def _anthropic(settings: Settings, model: str, system: str) -> LLMService:
    from anthropic import AsyncAnthropic
    from pipecat.services.anthropic.llm import AnthropicLLMService

    class ClaudeLLMService(AnthropicLLMService):
        async def _create_message_stream(self, api_call, params):
            if params.get("model") in _FALLBACK_MODELS:
                params["betas"] = [*params.get("betas", []), _FALLBACK_BETA]
                params["extra_body"] = {**params.get("extra_body", {}), "fallbacks": "default"}
            return await super()._create_message_stream(api_call, params)

    # Zero-arg client: resolves ANTHROPIC_API_KEY, or an `ant auth login` profile.
    client = (
        AsyncAnthropic(api_key=settings.anthropic_api_key)
        if settings.anthropic_api_key
        else AsyncAnthropic()
    )
    return ClaudeLLMService(
        api_key=settings.anthropic_api_key or "unused",
        client=client,
        settings=ClaudeLLMService.Settings(
            model=model,
            system_instruction=system,
            max_tokens=1024,
            # Low effort keeps time-to-first-token short for voice; the tasks
            # (look up slots, book) are simple and tool-driven.
            effort="low",
        ),
    )


def create_llm(
    settings: Settings, system: str, provider: str | None = None, model: str | None = None
) -> LLMService:
    """Per-employee provider/model override the deployment default (LLM_PROVIDER/LLM_MODEL)."""
    provider = (provider or settings.llm_provider).lower()
    model = model or (settings.llm_model if provider == settings.llm_provider.lower() else "")
    model = model or DEFAULT_MODELS.get(provider)
    kw: dict[str, Any] = {"system_instruction": system}
    if model:
        kw["model"] = model
    logger.info(f"LLM: {provider} {model or '(provider default)'}")

    if provider == "anthropic":
        return _anthropic(settings, model or DEFAULT_MODELS["anthropic"], system)
    if provider == "openai":
        from pipecat.services.openai.llm import OpenAILLMService

        return OpenAILLMService(
            api_key=settings.openai_api_key, settings=OpenAILLMService.Settings(**kw)
        )
    if provider == "openrouter":
        from pipecat.services.openrouter.llm import OpenRouterLLMService

        return OpenRouterLLMService(
            api_key=settings.openrouter_api_key, settings=OpenRouterLLMService.Settings(**kw)
        )
    if provider in ("gemini", "google"):
        from pipecat.services.google.llm import GoogleLLMService

        return GoogleLLMService(
            api_key=settings.gemini_api_key, settings=GoogleLLMService.Settings(**kw)
        )
    if provider in ("grok", "xai"):
        from pipecat.services.xai.llm import GrokLLMService

        return GrokLLMService(api_key=settings.xai_api_key, settings=GrokLLMService.Settings(**kw))
    raise ValueError(f"Unknown LLM_PROVIDER '{settings.llm_provider}'")


def llm_label(settings: Settings, provider: str | None = None, model: str | None = None) -> str:
    p = (provider or settings.llm_provider).lower()
    m = model or (settings.llm_model if p == settings.llm_provider.lower() else "")
    return f"{p}:{m or DEFAULT_MODELS.get(p, 'default')}"


def providers_configured(settings: Settings, provider: str | None = None) -> list[str]:
    """Names of missing API keys for a call to work (empty = ready)."""
    p = (provider or settings.llm_provider).lower()
    keys = {
        "openai": settings.openai_api_key,
        "openrouter": settings.openrouter_api_key,
        "gemini": settings.gemini_api_key,
        "google": settings.gemini_api_key,
        "grok": settings.xai_api_key,
        "xai": settings.xai_api_key,
    }
    missing = []
    # Anthropic can also authenticate via an `ant auth login` profile.
    if p in keys and not keys[p]:
        missing.append(f"{p.upper()}_API_KEY")
    if not settings.deepgram_api_key:
        missing.append("DEEPGRAM_API_KEY")
    return missing


def create_stt(
    settings: Settings, sample_rate: int | None = None, keyterms: list[str] | None = None
) -> STTService:
    """Keyterms: the business's own vocabulary (name, services, staff), which
    generic STT models get wrong on narrowband audio."""
    if settings.stt_provider != "deepgram":
        raise ValueError(f"Unsupported STT_PROVIDER '{settings.stt_provider}'")
    return DeepgramSTTService(
        api_key=settings.deepgram_api_key,
        sample_rate=sample_rate or settings.pipeline_in_sample_rate,
        settings=DeepgramSTTService.Settings(
            model=settings.stt_model,
            language="en-US",
            smart_format=True,
            punctuate=True,
            interim_results=True,
            keyterm=(keyterms or [])[:50],
        ),
    )


def create_tts(settings: Settings, voice: str | None = None, sample_rate: int = 8000) -> TTSService:
    """Phone calls ask Deepgram for 8 kHz directly (no resampling, fewer bytes;
    the line can't carry more). Browser calls use 24 kHz."""
    if settings.tts_provider != "deepgram":
        raise ValueError(f"Unsupported TTS_PROVIDER '{settings.tts_provider}'")
    return DeepgramTTSService(
        api_key=settings.deepgram_api_key,
        sample_rate=sample_rate,
        settings=DeepgramTTSService.Settings(voice=voice or settings.tts_voice),
    )
