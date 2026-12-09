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


def create_llm(settings: Settings, system: str) -> LLMService:
    provider = settings.llm_provider.lower()
    model = settings.llm_model or DEFAULT_MODELS.get(provider)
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


def llm_label(settings: Settings) -> str:
    p = settings.llm_provider.lower()
    return f"{p}:{settings.llm_model or DEFAULT_MODELS.get(p, 'default')}"


# Booking vocabulary that generic STT models get wrong on narrowband audio.
KEYTERMS = ["Maple Grove", "Maple Grove Dental", "cleaning", "checkup", "filling", "whitening"]


def create_stt(settings: Settings) -> STTService:
    if settings.stt_provider != "deepgram":
        raise ValueError(f"Unsupported STT_PROVIDER '{settings.stt_provider}'")
    return DeepgramSTTService(
        api_key=settings.deepgram_api_key,
        sample_rate=settings.pipeline_in_sample_rate,
        settings=DeepgramSTTService.Settings(
            model=settings.stt_model,
            language="en-US",
            smart_format=True,
            punctuate=True,
            interim_results=True,
            keyterm=KEYTERMS,
        ),
    )


def create_tts(settings: Settings) -> TTSService:
    if settings.tts_provider != "deepgram":
        raise ValueError(f"Unsupported TTS_PROVIDER '{settings.tts_provider}'")
    # Ask Deepgram for 8 kHz directly: no resampling step and fewer bytes on
    # the wire, since the phone line can't carry more anyway.
    return DeepgramTTSService(
        api_key=settings.deepgram_api_key,
        sample_rate=8000,
        settings=DeepgramTTSService.Settings(voice=settings.tts_voice),
    )
