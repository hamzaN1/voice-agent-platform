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

import time
import wave
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import TTSSpeakFrame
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
from vap.voice.latency import TurnLatencyObserver
from vap.voice.providers import create_llm, create_stt, create_tts, llm_label
from vap.voice.recorder import Recorder
from vap.voice.setup import CallSetup
from vap.voice.tools import CallState, ToolRuntime, register_tools, tools_schema

VAD_STOP_SECS = 0.2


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


def _recording_processor(setup: CallSetup, recorder: Recorder) -> FrameProcessor:
    """Stereo WAV: caller on the left channel, the employee on the right, so
    each side can be reviewed (and transcribed) on its own."""
    from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor

    buf = AudioBufferProcessor(num_channels=2, auto_start_recording=True)
    rel = recording_path(setup)

    @buf.event_handler("on_audio_data")
    async def _save(_buf, audio: bytes, sample_rate: int, num_channels: int):
        if not audio:
            return
        path = get_settings().recordings_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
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

    greeting = setup.compiled.greeting
    context = LLMContext(tools=tools_schema(setup.compiled.tools))
    context.add_message({"role": "assistant", "content": greeting})

    user_agg, assistant_agg = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=VAD_STOP_SECS)),
        ),
    )

    def on_turn(rec: dict) -> None:
        recorder.turn(rec)
        logger.info(
            f"Conversation {conv_id} turn {rec['idx']}: ttfa={rec['ttfa_ms']}ms "
            f"stt={rec['stt_ms']} llm={rec['llm_ttft_ms']} tts={rec['tts_ttfb_ms']}"
            f"{' (interrupted)' if rec['interrupted'] else ''}"
        )

    latency = TurnLatencyObserver(on_turn=on_turn)

    recording = _recording_processor(setup, recorder) if setup.record else None
    pipeline = Pipeline(
        [
            transport.input(),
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
    max_secs = setup.config.rules.max_call_minutes * 60 + 60  # hard stop after a grace minute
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
        # Fixed greeting via TTS only: no LLM round trip before the first words.
        await worker.queue_frames([TTSSpeakFrame(greeting, append_to_context=False)])

    @transport.event_handler("on_client_disconnected")
    async def _disconnected(_transport, *_args):
        logger.info(f"Conversation {conv_id}: caller side closed")
        if state.ended_by is None:
            state.ended_by = "caller"
        await worker.cancel()

    async def _watchdog():
        import asyncio

        await asyncio.sleep(max_secs)
        logger.warning(f"Conversation {conv_id}: max call length reached")
        state.ended_by = state.ended_by or "max_length"
        await worker.cancel()

    import asyncio

    watchdog = asyncio.create_task(_watchdog())
    runner = WorkerRunner(handle_sigint=False)
    try:
        await runner.add_workers(worker)
        await runner.run()
    finally:
        watchdog.cancel()
        latency.flush()
        if recording:
            await recording.stop_recording()  # no-op if End/Cancel already flushed it
        await recorder.finish(
            end_reason=state.ended_by or "unknown",
            outcome=state.outcome(),
            next_action=state.next_action,
            transfer_target=state.transfer_to,
        )
        logger.info(f"Conversation {conv_id} finished after {time.time() - started:.1f}s")
        if on_end:
            await on_end(state)
    return state
