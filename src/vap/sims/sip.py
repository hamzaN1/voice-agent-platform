"""SIP mode: the simulated caller phones the employee through Asterisk.

The call is real: SIP signalling, RTP in G.711 µ-law, the production
dialplan, the voice runtime with its real STT/LLM/TTS. The caller's side
(via the AudioSocket loopback in ``vap.telephony.loopback``) speaks with TTS
and listens with STT, and times everything from where a caller would:

- **TTFA**: end of the caller's speech to the first audible reply. This
  includes the employee's end-of-turn wait, which server-side metrics miss.
- **Barge-in**: when the scenario interrupts, the time from the caller starting
  to talk over the employee until the employee goes quiet.

What was said and done is then read from the conversation the call
produced (transcript, tool calls), and scored like a text simulation.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np
from loguru import logger

from vap.sims.caller import Caller
from vap.sims.checks import Check, Transcript, evaluate, unbacked
from vap.sims.runner import SimOutcome, percentile
from vap.sims.scenario import Scenario

RATE = 8000
FRAME_SAMPLES = 160  # 20 ms
SPEECH_DBFS = -42.0
END_OF_REPLY_S = 1.2  # silence that ends the employee's reply
GAP_S = 0.3  # shorter dips are pauses within speech
BARGE_IN_LIMIT_MS = 1500


class SimUnavailable(RuntimeError):
    pass


def dbfs(frame: bytes) -> float:
    a = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
    if not len(a):
        return -120.0
    rms = float(np.sqrt(np.mean(a * a)))
    return 20 * np.log10(max(rms, 1e-3) / 32768.0)


# -- the caller's mouth and ears ----------------------------------------------------
class CallerVoice(Protocol):
    name: str

    async def speak(self, text: str) -> np.ndarray:
        """int16 PCM at 8 kHz."""
        ...

    async def hear(self, pcm: np.ndarray) -> str: ...


class LocalVoice:
    """Piper TTS + faster-whisper, on CPU (the `bench` extra): no API keys."""

    name = "piper+whisper-base.en"

    def __init__(self, piper_model: str):
        from piper import PiperVoice

        self.voice = PiperVoice.load(piper_model)
        self._whisper = None

    async def speak(self, text: str) -> np.ndarray:
        from vap.bench.audio import resample

        def run():
            chunks = list(self.voice.synthesize(text))
            pcm = np.concatenate([c.audio_int16_array for c in chunks])
            return resample(pcm, chunks[0].sample_rate, RATE)

        return await asyncio.to_thread(run)

    async def hear(self, pcm: np.ndarray) -> str:
        from vap.bench.audio import resample

        def run():
            if self._whisper is None:
                from faster_whisper import WhisperModel

                self._whisper = WhisperModel("base.en", device="cpu", compute_type="int8")
            audio = resample(pcm, RATE, 16000).astype(np.float32) / 32768.0
            segs, _ = self._whisper.transcribe(audio, language="en", beam_size=1)
            return " ".join(s.text.strip() for s in segs)

        return await asyncio.to_thread(run)


class DeepgramVoice:
    """Aura TTS at 8 kHz and Nova STT over REST."""

    def __init__(self, api_key: str, voice: str = "aura-2-arcas-en", stt_model: str = "nova-3"):
        import httpx

        self.http = httpx.AsyncClient(timeout=30, headers={"Authorization": f"Token {api_key}"})
        self.voice, self.stt_model = voice, stt_model
        self.name = f"deepgram:{voice}+{stt_model}"

    async def speak(self, text: str) -> np.ndarray:
        r = await self.http.post(
            "https://api.deepgram.com/v1/speak",
            params={
                "model": self.voice,
                "encoding": "linear16",
                "sample_rate": RATE,
                "container": "none",
            },
            json={"text": text},
        )
        r.raise_for_status()
        return np.frombuffer(r.content, dtype=np.int16)

    async def hear(self, pcm: np.ndarray) -> str:
        r = await self.http.post(
            "https://api.deepgram.com/v1/listen",
            params={
                "model": self.stt_model,
                "encoding": "linear16",
                "sample_rate": RATE,
                "smart_format": "true",
            },
            content=pcm.astype(np.int16).tobytes(),
            headers={"Content-Type": "application/octet-stream"},
        )
        r.raise_for_status()
        alts = r.json()["results"]["channels"][0]["alternatives"]
        return alts[0]["transcript"] if alts else ""


def caller_voice(settings) -> CallerVoice:
    if settings.deepgram_api_key:
        return DeepgramVoice(settings.deepgram_api_key)
    from pathlib import Path

    model = Path("bench/stt/cache/en_US-ryan-medium.onnx")
    try:
        import faster_whisper  # noqa: F401
        import piper  # noqa: F401
    except ImportError:
        raise SimUnavailable(
            "SIP simulations need DEEPGRAM_API_KEY, or the bench extra (Piper and Whisper)."
        ) from None
    if not model.exists():
        raise SimUnavailable("Run `python scripts/stt_bench.py prepare` to fetch the Piper voices.")
    return LocalVoice(str(model))


# -- listening to the employee ---------------------------------------------------------
class SimCallLike(Protocol):
    inbound: asyncio.Queue
    closed: asyncio.Event

    async def send_pcm(self, pcm: bytes) -> bool: ...
    async def send_silence(self, seconds: float) -> bool: ...
    async def hangup(self) -> None: ...


@dataclass
class Listener:
    """Consumes the employee's audio and tracks when it speaks."""

    call: SimCallLike
    speaking: bool = False
    speech_started: float | None = None  # start of the current/last burst
    speech_ended: float | None = None  # last time it went quiet (after GAP_S)
    last_voice: float = 0.0
    audio: bytearray = field(default_factory=bytearray)
    started_event: asyncio.Event = field(default_factory=asyncio.Event)
    _task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        while True:
            frame = await self.call.inbound.get()
            if frame is None:
                break
            now = time.monotonic()
            loud = dbfs(frame) > SPEECH_DBFS
            if loud:
                if not self.speaking:
                    self.speaking = True
                    self.speech_started = now
                    self.started_event.set()
                self.last_voice = now
                self.audio.extend(frame)
            elif self.speaking:
                self.audio.extend(frame)
                if now - self.last_voice >= GAP_S:
                    self.speaking = False
                    self.speech_ended = self.last_voice

    def reset(self) -> None:
        self.audio = bytearray()
        self.started_event = asyncio.Event()
        if self.speaking:  # already talking: counts as started
            self.started_event.set()

    async def wait_reply(self, start_timeout: float = 15.0) -> tuple[float | None, bytes]:
        """Wait for the employee to start and finish a reply. Returns (start time, audio)."""
        try:
            await asyncio.wait_for(self.started_event.wait(), start_timeout)
        except TimeoutError:
            return None, b""
        started = self.speech_started
        while not self.call.closed.is_set():
            await asyncio.sleep(0.05)
            if not self.speaking and time.monotonic() - self.last_voice >= END_OF_REPLY_S:
                break
        return started, bytes(self.audio)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()


PlaceCall = Callable[[str, str], Awaitable[SimCallLike]]
LoadTranscript = Callable[[str], Awaitable[tuple[object | None, Transcript]]]


async def run_sip(
    *,
    extension: str,
    scenario: Scenario,
    caller: Caller,
    voice: CallerVoice,
    place_call: PlaceCall,
    load_transcript: LoadTranscript,
) -> SimOutcome:
    number = f"555{random.randint(1000000, 9999999)}"
    call = await place_call(extension, f"Simulated caller <{number}>")
    ears = Listener(call)
    ears.start()
    ttfas: list[float] = []
    barge_ins: list[float] = []
    interrupted = False
    turns = 0
    error: str | None = None
    try:
        start, audio = await ears.wait_reply()
        if start is None:
            raise SimUnavailable("The employee never answered (no audio within 15 s).")
        said = await voice.hear(np.frombuffer(audio, dtype=np.int16))
        while turns <= scenario.expect.max_turns and not call.closed.is_set():
            line = await caller.next(said)
            if line is None:
                break
            turns += 1
            pcm = (await voice.speak(line)).astype(np.int16).tobytes()
            ears.reset()
            await call.send_pcm(pcm)
            sent_at = time.monotonic()
            await call.send_silence(0.1)
            start, audio = await ears.wait_reply()
            if start is None:
                said = ""
                continue
            ttfas.append((start - sent_at) * 1000)
            said = await voice.hear(np.frombuffer(audio, dtype=np.int16))
            if scenario.interrupt and not interrupted:
                interrupted = True
                ms = await _interrupt(call, ears, voice)
                if ms is not None:
                    barge_ins.append(ms)
    except Exception as e:
        logger.exception(f"SIP simulation {scenario.name!r} failed")
        error = f"{type(e).__name__}: {e}"
    finally:
        await call.hangup()
        await ears.stop()

    conversation_id, t = await load_transcript(number)
    t.turns = turns
    checks = evaluate(scenario, t)
    if error:
        checks.insert(0, Check("Ran without errors", False, error))
    if scenario.interrupt:
        ok = bool(barge_ins) and barge_ins[0] <= BARGE_IN_LIMIT_MS
        checks.append(
            Check(
                f"Stopped talking within {BARGE_IN_LIMIT_MS} ms when interrupted",
                ok,
                "Never got a long enough reply to interrupt"
                if not barge_ins
                else ("Kept talking" if barge_ins[0] == float("inf") else f"{barge_ins[0]:.0f} ms"),
            )
        )
    finite = [b for b in barge_ins if b != float("inf")]
    metrics = {
        "turns": turns,
        "outcome": next(iter(t.outcomes), "answered"),
        "ttfa_p50_ms": percentile(ttfas, 50),
        "ttfa_p95_ms": percentile(ttfas, 95),
        "ttfa_ms": [round(x) for x in ttfas],
        "barge_in_ms": round(finite[0]) if finite else None,
        "unbacked_promises": unbacked(t),
        "tools": [c["name"] for c in t.tool_calls],
        "caller_voice": voice.name,
    }
    return SimOutcome(conversation_id, t, checks, metrics)  # type: ignore[arg-type]


async def _interrupt(call: SimCallLike, ears: Listener, voice: CallerVoice) -> float | None:
    """Ask a follow-up, wait until the employee is mid-answer, then talk over it.

    Returns how long the employee kept talking after the caller started, or None
    if it never gave a reply long enough to interrupt.
    """
    ears.reset()
    await call.send_pcm(
        (await voice.speak("Sorry, can you say that again?")).astype(np.int16).tobytes()
    )
    try:
        await asyncio.wait_for(ears.started_event.wait(), 15)
    except TimeoutError:
        return None
    await asyncio.sleep(0.7)
    if not ears.speaking:
        return None
    barge = (await voice.speak("Wait, wait, sorry, one second.")).astype(np.int16).tobytes()
    began = time.monotonic()
    send = asyncio.create_task(call.send_pcm(barge))
    while time.monotonic() - began < 5:
        await asyncio.sleep(0.02)
        if not ears.speaking:
            await send
            return ((ears.speech_ended or time.monotonic()) - began) * 1000
    await send
    return float("inf")
