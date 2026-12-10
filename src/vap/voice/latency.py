"""Per-turn latency tracing.

A Pipecat observer that watches frames move through the pipeline and turns
them into one record per conversational turn:

    end of user speech ──stt_ms──► final transcript
    LLM request start ──llm_ttft_ms──► first token (text or tool call)
    TTS request start ──tts_ttfb_ms──► first synthesized audio
    end of user speech ──ttfa_ms──► first bot audio frame sent to Asterisk

"End of user speech" is the Silero VAD stop event minus its ``stop_secs``
confirmation window, i.e. the moment the caller actually went quiet, not the
moment VAD became sure of it. TTFA therefore includes the VAD window and the
turn detector's decision time, which is what a caller experiences.

All times are wall-clock (``time.time()``) taken when the observer sees the
frame. The audio still has to cross Asterisk and the phone's jitter buffer;
the eval harness measures that full path from the caller side separately.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
    InterruptionFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    MetricsFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSTextFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.metrics.metrics import TTFBMetricsData
from pipecat.observers.base_observer import BaseObserver, FramePushed


def _ms(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return round((b - a) * 1000, 1)


@dataclass
class Turn:
    idx: int
    user_parts: list[str] = field(default_factory=list)
    bot_parts: list[str] = field(default_factory=list)
    speech_end: float | None = None
    transcript_at: float | None = None
    turn_end: float | None = None
    llm_start: float | None = None
    llm_first: float | None = None
    tts_start: float | None = None
    tts_first_audio: float | None = None
    bot_started: float | None = None
    interrupted: bool = False
    tool_calls: list[dict] = field(default_factory=list)
    service_ttfb: dict[str, float] = field(default_factory=dict)

    def record(self) -> dict[str, Any]:
        return {
            "idx": self.idx,
            "user_text": " ".join(self.user_parts).strip() or None,
            "bot_text": " ".join(self.bot_parts).strip() or None,
            "interrupted": int(self.interrupted),
            "user_stopped_at": self.speech_end,
            "stt_ms": _ms(self.speech_end, self.transcript_at),
            "llm_ttft_ms": _ms(self.llm_start, self.llm_first),
            "tts_ttfb_ms": _ms(self.tts_start, self.tts_first_audio),
            "ttfa_ms": _ms(self.speech_end, self.bot_started),
            "tool_calls": self.tool_calls,
            "service_ttfb": self.service_ttfb,
        }


class TurnLatencyObserver(BaseObserver):
    """Builds :class:`Turn` records and hands each finished one to ``on_turn``.

    Turn 0 is the greeting (no user speech); its ``ttfa_ms`` is measured from
    pipeline start instead.
    """

    def __init__(
        self,
        on_turn: Callable[[dict[str, Any]], None],
        clock: Callable[[], float] = time.time,
        first_idx: int = 0,
    ):
        super().__init__()
        self._on_turn = on_turn
        self._clock = clock
        self._seen: deque[int] = deque(maxlen=512)
        self._seen_set: set[int] = set()
        self._next_idx = first_idx
        self._turn: Turn | None = None
        self._pending_speech_end: float | None = None
        self._pending_user: list[str] = []
        self._pending_transcript_at: float | None = None
        self._bot_speaking = False
        self.turns: list[dict[str, Any]] = []
        self.start_greeting()

    @property
    def next_idx(self) -> int:
        """The index the next turn would get (a resumed call continues from here)."""
        return self._next_idx

    # -- lifecycle -----------------------------------------------------------
    def start_greeting(self):
        """(Re)start the greeting turn's clock, e.g. when the caller connects.

        If the open turn hasn't produced anything yet it is reused, so the
        greeting stays turn 0 however many times this is called before audio.
        """
        t = self._turn
        if t and t.bot_started is None and not t.user_parts and not t.bot_parts:
            t.speech_end = self._clock()
            return
        self._turn = Turn(idx=self._next_idx, speech_end=self._clock())
        self._next_idx += 1

    def _new_turn(self) -> Turn:
        t = Turn(idx=self._next_idx)
        self._next_idx += 1
        return t

    def _finish(self):
        t = self._turn
        self._turn = None
        if t is None:
            return
        if t.bot_started is None and not t.user_parts and not t.bot_parts:
            return
        rec = t.record()
        self.turns.append(rec)
        self._on_turn(rec)

    def flush(self):
        """Close the open turn (call ended)."""
        self._finish()

    def _first_time(self, frame) -> bool:
        fid = frame.id
        if fid in self._seen_set:
            return False
        if len(self._seen) == self._seen.maxlen:
            self._seen_set.discard(self._seen[0])
        self._seen.append(fid)
        self._seen_set.add(fid)
        return True

    # -- observer ------------------------------------------------------------
    async def on_push_frame(self, data: FramePushed):
        frame = data.frame
        if not self._first_time(frame):
            return
        self.handle(frame)

    def handle(self, frame) -> None:  # split out for unit tests
        now = self._clock()

        if isinstance(frame, VADUserStartedSpeakingFrame):
            if self._bot_speaking and self._turn is not None:
                self._turn.interrupted = True
            return

        if isinstance(frame, VADUserStoppedSpeakingFrame):
            self._pending_speech_end = frame.timestamp - frame.stop_secs
            return

        if isinstance(frame, TranscriptionFrame):
            if frame.text.strip():
                self._pending_user.append(frame.text.strip())
                self._pending_transcript_at = now
            return

        if isinstance(frame, UserStoppedSpeakingFrame):
            # The turn strategy decided the user is done: a new bot turn starts.
            if not self._pending_user:
                return
            self._finish()
            t = self._new_turn()
            t.user_parts = self._pending_user
            t.speech_end = self._pending_speech_end or self._pending_transcript_at
            t.transcript_at = self._pending_transcript_at
            t.turn_end = now
            self._turn = t
            self._pending_user = []
            self._pending_speech_end = None
            self._pending_transcript_at = None
            return

        t = self._turn
        if t is None:
            return

        if isinstance(frame, LLMFullResponseStartFrame):
            if t.llm_start is None:
                t.llm_start = now
        elif isinstance(frame, LLMTextFrame):
            if t.llm_first is None and t.llm_start is not None and frame.text:
                t.llm_first = now
        elif isinstance(frame, FunctionCallInProgressFrame):
            if t.llm_first is None and t.llm_start is not None:
                t.llm_first = now
            t.tool_calls.append(
                {
                    "id": frame.tool_call_id,
                    "name": frame.function_name,
                    "args": frame.arguments,
                    "at": now,
                }
            )
        elif isinstance(frame, FunctionCallResultFrame):
            for tc in t.tool_calls:
                if tc["id"] == frame.tool_call_id:
                    tc["result"] = frame.result
                    tc["ms"] = _ms(tc["at"], now)
        elif isinstance(frame, TTSStartedFrame):
            if t.tts_start is None:
                t.tts_start = now
        elif isinstance(frame, TTSAudioRawFrame):
            if t.tts_first_audio is None:
                t.tts_first_audio = now
        elif isinstance(frame, TTSTextFrame):
            if frame.text:
                t.bot_parts.append(frame.text)
        elif isinstance(frame, BotStartedSpeakingFrame):
            self._bot_speaking = True
            if t.bot_started is None:
                t.bot_started = now
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_speaking = False
        elif isinstance(frame, InterruptionFrame):
            if self._bot_speaking:
                t.interrupted = True
                self._bot_speaking = False
        elif isinstance(frame, MetricsFrame):
            for d in frame.data:
                if isinstance(d, TTFBMetricsData) and d.value:
                    key = d.processor.split("#")[0]
                    t.service_ttfb.setdefault(key, round(d.value * 1000, 1))
