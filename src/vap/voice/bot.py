"""One call = one Pipecat pipeline, configured by a Virtual Employee.

    transport.input ─► STT ─► user aggregator (VAD + Smart Turn) ─► LLM (+ tools)
                                                                     │
    transport.output ◄─ TTS ◄────────────────────────────────────────┘
          │
    assistant aggregator

Barge-in: Silero VAD detects the caller starting to speak while the bot is
talking; the user aggregator broadcasts an interruption that flushes TTS and
the transport's output queue. End of turn: Smart Turn v3 (local ONNX model)
decides whether a pause means the caller is finished.

The same pipeline serves phone calls (AudioSocket, 8 kHz) and browser test
calls (WebRTC, 16 kHz in / 24 kHz out); only the transport and rates differ.
"""

from __future__ import annotations

import asyncio
import time
import wave
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (
    EndWorkerFrame,
    InterruptionWorkerFrame,
    LLMMessagesAppendFrame,
    LLMRunFrame,
    TTSSpeakFrame,
)
from pipecat.observers.base_observer import BaseObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.services.llm_service import LLMService
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.transports.base_transport import BaseTransport
from pipecat.workers.runner import WorkerRunner

from vap.config import Settings, get_settings
from vap.employees.compiler import runtime_context
from vap.scheduling.scheduler import Clock
from vap.voice.keypad import Keypad
from vap.voice.latency import TurnLatencyObserver
from vap.voice.providers import create_llm, create_stt, create_tts, llm_label
from vap.voice.recorder import Recorder
from vap.voice.setup import CallSetup
from vap.voice.tools import CallState, ToolRuntime, register_tools, tools_schema

VAD_STOP_SECS = 0.2

RECORDING_NOTICE = "Just so you know, this call is recorded."
STILL_THERE = "Are you still there?"
SILENCE_GOODBYE = "I'll let you go for now. Feel free to call back any time. Goodbye."
TIME_UP = (
    "I'm sorry, we've reached the time limit for this call, so I need to let you go. "
    "Please call back if there's anything else. Goodbye."
)
HARD_STOP_GRACE_S = 20


@dataclass(frozen=True)
class AudioRates:
    inp: int
    out: int


PHONE_RATES = AudioRates(8000, 8000)
WEB_RATES = AudioRates(16000, 24000)


class ServiceSet:
    """STT/LLM/TTS for one call. Injectable so tests can use fakes."""

    def __init__(self, stt: STTService, llm: LLMService, tts: TTSService, label: str = ""):
        self.stt = stt
        self.llm = llm
        self.tts = tts
        self.label = label


ServiceFactory = Callable[[Settings, CallSetup, str, AudioRates], ServiceSet]


def default_services(
    settings: Settings, setup: CallSetup, system: str, rates: AudioRates
) -> ServiceSet:
    llm_cfg = setup.config.llm
    return ServiceSet(
        create_stt(settings, sample_rate=rates.inp, keyterms=setup.keyterms()),
        create_llm(settings, system, provider=llm_cfg.provider, model=llm_cfg.model or None),
        create_tts(settings, voice=setup.config.persona.voice, sample_rate=rates.out),
        label=llm_label(settings, llm_cfg.provider, llm_cfg.model or None),
    )


def recording_path(setup: CallSetup) -> Path:
    """Relative to RECORDINGS dir: <workspace>/<conversation>.wav"""
    return Path(str(setup.workspace_id)) / f"{setup.conversation_id}.wav"


def _recording_processor(setup: CallSetup, recorder: Recorder, append: bool) -> FrameProcessor:
    """Stereo WAV: caller on the left channel, the employee on the right, so
    each side can be reviewed (and transcribed) on its own. A call that comes
    back from an unanswered transfer is appended to the same file."""
    from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor

    buf = AudioBufferProcessor(num_channels=2, auto_start_recording=True)
    rel = recording_path(setup)

    @buf.event_handler("on_audio_data")
    async def _save(_buf, audio: bytes, sample_rate: int, num_channels: int):
        if not audio:
            return
        path = get_settings().recordings_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if append and path.exists():
            with wave.open(str(path), "rb") as old:
                if old.getframerate() == sample_rate and old.getnchannels() == num_channels:
                    audio = old.readframes(old.getnframes()) + audio
        with wave.open(str(path), "wb") as w:
            w.setnchannels(num_channels)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes(audio)
        recorder.update(recording_path=str(rel))
        logger.info(f"Conversation {setup.conversation_id}: recording saved ({len(audio)} bytes)")

    return buf


def system_prompt_for(setup: CallSetup, clock: Clock) -> str:
    return (
        setup.compiled.system_prompt
        + "\n"
        + runtime_context(
            setup.profile,
            clock.now(),
            caller_number=setup.caller_number,
            caller_name=setup.contact_name,
            channel=setup.channel,
        )
    )


async def run_call(
    *,
    transport: BaseTransport,
    setup: CallSetup,
    settings: Settings,
    rates: AudioRates = PHONE_RATES,
    state: CallState | None = None,
    clock: Clock | None = None,
    services: ServiceFactory = default_services,
    extra_processors: list[FrameProcessor] | None = None,
    extra_observers: list[BaseObserver] | None = None,
    on_end: Callable[[CallState], Awaitable[None]] | None = None,
) -> CallState:
    assert setup.conversation_id, "start_conversation() first"
    conv_id = setup.conversation_id
    state = state or CallState()
    clock = clock or Clock(setup.tz)
    recorder = Recorder(setup.workspace_id, conv_id)
    recorder.start()

    system = system_prompt_for(setup, clock)
    svc = services(settings, setup, system, rates)
    runtime = ToolRuntime(setup, state, recorder, clock)
    register_tools(svc.llm, runtime)

    rules = setup.config.rules
    greeting = setup.compiled.greeting
    resume_note, state.resume_note = state.resume_note, None
    if resume_note:
        # Back from a transfer nobody answered: same conversation, the employee
        # is told what happened and speaks first.
        context = LLMContext(
            messages=[*state.messages, {"role": "user", "content": resume_note}],
            tools=tools_schema(setup.compiled.tools),
        )
        recorder.transcript("system", resume_note.removeprefix("[System note: ").split(",")[0])
    else:
        context = LLMContext(tools=tools_schema(setup.compiled.tools))
        context.add_message({"role": "assistant", "content": greeting})

    user_agg, assistant_agg = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=VAD_STOP_SECS)),
            user_idle_timeout=float(rules.silence_timeout_s),
        ),
    )

    def on_turn(rec: dict) -> None:
        recorder.turn(rec)
        logger.info(
            f"Conversation {conv_id} turn {rec['idx']}: ttfa={rec['ttfa_ms']}ms "
            f"stt={rec['stt_ms']} llm={rec['llm_ttft_ms']} tts={rec['tts_ttfb_ms']}"
            f"{' (interrupted)' if rec['interrupted'] else ''}"
        )

    latency = TurnLatencyObserver(on_turn=on_turn, first_idx=state.next_turn_idx)
    worker: PipelineWorker  # assigned below; the handlers run once it exists

    async def say_and_end(text: str) -> None:
        await worker.queue_frames(
            [
                InterruptionWorkerFrame(),
                TTSSpeakFrame(text, append_to_context=False),
                EndWorkerFrame(),
            ]
        )

    transfer = setup.config.skill("transfer")
    press_zero = transfer.press_zero if transfer and "transfer_call" in runtime.specs else None

    async def on_zero() -> None:
        result = await runtime.call(
            "transfer_call", {"target": press_zero, "reason": "The caller pressed 0"}
        )
        if "error" in result:
            await worker.queue_frames(
                [InterruptionWorkerFrame(), TTSSpeakFrame(f"Sorry, {press_zero} isn't available.")]
            )
            return
        logger.info(f"Conversation {conv_id}: caller pressed 0 for {press_zero}")
        await say_and_end(f"Putting you through to {press_zero} now.")

    async def on_digits(entry: str) -> None:
        recorder.transcript("user", f"(keypad) {entry}")
        await worker.queue_frames(
            [
                LLMMessagesAppendFrame(
                    [{"role": "user", "content": f"[The caller typed {entry} on their keypad]"}],
                    run_llm=True,
                )
            ]
        )

    keypad = Keypad(on_zero=on_zero if press_zero else None, on_digits=on_digits)

    recording = (
        _recording_processor(setup, recorder, append=state.resumes > 0) if setup.record else None
    )
    pipeline = Pipeline(
        [
            transport.input(),
            keypad,
            *(extra_processors or []),
            svc.stt,
            user_agg,
            svc.llm,
            svc.tts,
            transport.output(),
            *([recording] if recording else []),
            assistant_agg,
        ]
    )
    if state.started_at is None:
        state.started_at = time.monotonic()
    # The limit covers the whole call, including time before a transfer came back.
    max_secs = rules.max_call_minutes * 60 - (time.monotonic() - state.started_at)
    if state.resumes:
        max_secs = max(30.0, max_secs)  # time to say goodbye after a failed transfer
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=rates.inp,
            audio_out_sample_rate=rates.out,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=[latency, *(extra_observers or [])],
        idle_timeout_secs=120,
    )
    recorder.update(
        meta={
            "employee_name": setup.employee_name,
            "llm": svc.label,
            "stt": settings.stt_model,
            "tts": setup.config.persona.voice,
            "rates": [rates.inp, rates.out],
        }
    )
    started = time.time()

    @transport.event_handler("on_client_connected")
    async def _connected(_transport, *_args):
        latency.start_greeting()
        if resume_note:
            await worker.queue_frames([LLMRunFrame()])
            return
        frames = []
        if setup.announce_recording:
            frames.append(TTSSpeakFrame(RECORDING_NOTICE, append_to_context=False))
        # Fixed greeting via TTS only: no LLM round trip before the first words.
        frames.append(TTSSpeakFrame(greeting, append_to_context=False))
        await worker.queue_frames(frames)

    # Silence: one check-in, then a polite goodbye. Speaking resets the count.
    quiet = {"checks": 0}

    @user_agg.event_handler("on_user_turn_idle")
    async def _idle(_agg, *_args):
        quiet["checks"] += 1
        if quiet["checks"] == 1:
            logger.info(f"Conversation {conv_id}: caller silent, checking in")
            await worker.queue_frames([TTSSpeakFrame(STILL_THERE)])
            return
        logger.info(f"Conversation {conv_id}: caller still silent, ending")
        state.ended_by = state.ended_by or "silence"
        await say_and_end(SILENCE_GOODBYE)

    @user_agg.event_handler("on_user_turn_started")
    async def _spoke(_agg, *_args):
        quiet["checks"] = 0

    @transport.event_handler("on_client_disconnected")
    async def _disconnected(_transport, *_args):
        logger.info(f"Conversation {conv_id}: caller side closed")
        if state.ended_by is None:
            state.ended_by = "caller"
        await worker.cancel()

    async def _watchdog():
        await asyncio.sleep(max_secs)
        logger.warning(f"Conversation {conv_id}: max call length reached")
        state.ended_by = state.ended_by or "max_length"
        await say_and_end(TIME_UP)
        await asyncio.sleep(HARD_STOP_GRACE_S)
        await worker.cancel()

    watchdog = asyncio.create_task(_watchdog())
    runner = WorkerRunner(handle_sigint=False)
    state.active = True
    try:
        await runner.add_workers(worker)
        await runner.run()
    finally:
        watchdog.cancel()
        latency.flush()
        state.active = False
        state.messages = list(context.get_messages())
        state.next_turn_idx = latency.next_idx
        if recording:
            await recording.stop_recording()  # no-op if End/Cancel already flushed it
        # A transfer may still come back (no answer); analysis waits for the
        # dialplan's hangup in that case, so the call is analysed once, whole.
        await recorder.finish(
            analyze=not state.next_action.startswith("transfer:"),
            end_reason=state.ended_by or "unknown",
            outcome=state.outcome(),
            next_action=state.next_action,
            transfer_target=state.transfer_to,
        )
        logger.info(f"Conversation {conv_id} finished after {time.time() - started:.1f}s")
        if on_end:
            await on_end(state)
    return state
