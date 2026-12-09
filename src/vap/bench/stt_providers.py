"""Batch STT adapters for the 8 kHz benchmark.

Each adapter takes 16-bit PCM + sample rate and returns text. Cloud adapters
are only offered when their API key is set; local faster-whisper models are
always available (CPU, int8).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache

import httpx
import numpy as np

from vap.bench.audio import wav_bytes
from vap.config import get_settings


@dataclass
class Provider:
    name: str
    needs: str | None  # env var that must be set, or None for local
    transcribe: Callable[[np.ndarray, int], str]
    accepts_8k: bool = True  # False: model needs 16 kHz, so "tel8" is skipped


# -- Deepgram (pre-recorded REST endpoint, same models as streaming) -----------
def _deepgram(model: str) -> Callable[[np.ndarray, int], str]:
    def run(pcm: np.ndarray, rate: int) -> str:
        key = get_settings().deepgram_api_key
        r = httpx.post(
            "https://api.deepgram.com/v1/listen",
            params={"model": model, "smart_format": "true", "language": "en-US"},
            headers={"Authorization": f"Token {key}", "Content-Type": "audio/wav"},
            content=wav_bytes(pcm, rate),
            timeout=60,
        )
        r.raise_for_status()
        alts = r.json()["results"]["channels"][0]["alternatives"]
        return alts[0]["transcript"] if alts else ""

    return run


# -- OpenAI --------------------------------------------------------------------
def _openai(model: str) -> Callable[[np.ndarray, int], str]:
    def run(pcm: np.ndarray, rate: int) -> str:
        from openai import OpenAI

        client = OpenAI(api_key=get_settings().openai_api_key)
        res = client.audio.transcriptions.create(
            model=model, file=("clip.wav", wav_bytes(pcm, rate), "audio/wav"), language="en"
        )
        return res.text

    return run


# -- Gemini --------------------------------------------------------------------
def _gemini(model: str) -> Callable[[np.ndarray, int], str]:
    def run(pcm: np.ndarray, rate: int) -> str:
        from google import genai
        from google.genai import types

        client = _gemini_client()
        res = client.models.generate_content(
            model=model,
            contents=[
                "Transcribe this phone audio verbatim. Output only the transcript text.",
                types.Part.from_bytes(data=wav_bytes(pcm, rate), mime_type="audio/wav"),
            ],
        )
        del genai
        return (res.text or "").strip()

    return run


@cache
def _gemini_client():
    from google import genai

    return genai.Client(api_key=get_settings().gemini_api_key)


# -- local faster-whisper -------------------------------------------------------
@cache
def _whisper_model(size: str):
    from faster_whisper import WhisperModel

    return WhisperModel(size, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)


def _whisper(size: str) -> Callable[[np.ndarray, int], str]:
    def run(pcm: np.ndarray, rate: int) -> str:
        assert rate == 16000, "faster-whisper expects 16 kHz"
        audio = pcm.astype(np.float32) / 32768.0
        segments, _ = _whisper_model(size).transcribe(
            audio, language="en", beam_size=5, vad_filter=False
        )
        return " ".join(s.text.strip() for s in segments)

    return run


PROVIDERS: dict[str, Provider] = {
    p.name: p
    for p in [
        Provider("deepgram-nova-3", "DEEPGRAM_API_KEY", _deepgram("nova-3")),
        Provider("deepgram-nova-2-phonecall", "DEEPGRAM_API_KEY", _deepgram("nova-2-phonecall")),
        Provider("openai-gpt-4o-transcribe", "OPENAI_API_KEY", _openai("gpt-4o-transcribe")),
        Provider(
            "openai-gpt-4o-mini-transcribe", "OPENAI_API_KEY", _openai("gpt-4o-mini-transcribe")
        ),
        Provider("openai-whisper-1", "OPENAI_API_KEY", _openai("whisper-1")),
        Provider(
            "gemini-flash",
            "GEMINI_API_KEY",
            _gemini(os.environ.get("GEMINI_STT_MODEL", "gemini-2.5-flash")),
        ),
        Provider("whisper-small.en (local)", None, _whisper("small.en"), accepts_8k=False),
        Provider("whisper-base.en (local)", None, _whisper("base.en"), accepts_8k=False),
    ]
}


def _key_set(env: str) -> bool:
    s = get_settings()
    return bool(os.environ.get(env) or getattr(s, env.lower(), ""))


def available_providers(names: list[str] | None = None) -> list[Provider]:
    out = []
    for name, p in PROVIDERS.items():
        if names and name not in names:
            continue
        if p.needs and not _key_set(p.needs):
            continue
        out.append(p)
    return out
