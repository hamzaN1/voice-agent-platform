"""Fake STT/LLM/TTS built on Pipecat's real base classes (no network, no keys)."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator

import numpy as np
from pipecat.frames.frames import Frame, LLMContextFrame
from pipecat.services.llm_service import LLMService
from pipecat.services.settings import NOT_GIVEN, LLMSettings, STTSettings, TTSSettings
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService

from vap.voice.bot import AudioRates, ServiceSet


def complete(settings_cls):
    """A settings object with every field explicitly set (None where unsupported)."""
    import dataclasses

    obj = settings_cls()
    for f in dataclasses.fields(obj):
        if getattr(obj, f.name) is NOT_GIVEN:
            setattr(obj, f.name, [] if f.name == "extensions" else None)
    return obj


class FakeSTT(STTService):
    def __init__(self, sample_rate: int):
        super().__init__(sample_rate=sample_rate, settings=complete(STTSettings))

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        yield None


class FakeLLM(LLMService):
    """Accepts tool registration; never generates (the greeting needs no LLM)."""

    def __init__(self):
        super().__init__(settings=complete(LLMSettings))
        self.contexts = 0

    async def process_frame(self, frame, direction):
        # Like real services: handle context frames, forward everything else.
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            self.contexts += 1
        else:
            await self.push_frame(frame, direction)


class FakeTTS(TTSService):
    """A 440 Hz tone, 60 ms per word, at the requested sample rate."""

    def __init__(self, rate: int):
        super().__init__(sample_rate=rate, settings=complete(TTSSettings))
        self.rate = rate
        self.spoken: list[str] = []

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        self.spoken.append(text)
        n = int(self.rate * 0.06 * max(1, len(text.split())))
        t = np.arange(n) / self.rate
        pcm = (np.sin(2 * np.pi * 440 * t) * 6000).astype("<i2").tobytes()

        async def chunks() -> AsyncIterator[bytes]:
            for i in range(0, len(pcm), 640):
                yield pcm[i : i + 640]

        async for frame in self._stream_audio_frames_from_iterator(
            chunks(), in_sample_rate=self.rate, context_id=context_id
        ):
            yield frame


class FakeServices:
    def __init__(self):
        self.created: list[ServiceSet] = []
        self.systems: list[str] = []

    def __call__(self, settings, setup, system: str, rates: AudioRates) -> ServiceSet:
        svc = ServiceSet(FakeSTT(sample_rate=rates.inp), FakeLLM(), FakeTTS(rates.out), "fake")
        self.created.append(svc)
        self.systems.append(system)
        return svc
