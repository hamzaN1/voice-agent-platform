"""One phone call = one Pipecat pipeline.

    Asterisk ─AudioSocket─► transport.input ─► STT ─► user aggregator (VAD + Smart Turn)
                                                        │
          ◄─AudioSocket── transport.output ◄─ TTS ◄─ LLM (+ tools)
                                  │
                         assistant aggregator

Barge-in: Silero VAD detects the caller starting to speak while the bot is
talking; the user aggregator broadcasts an interruption that flushes TTS and
the transport's output queue. End of turn: Smart Turn v3 (local ONNX model)
decides whether a pause means the caller is finished.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable

from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import Frame, TTSSpeakFrame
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

from vap.agent.latency import TurnLatencyObserver
from vap.agent.prompt import GREETING, system_prompt
from vap.agent.providers import create_llm, create_stt, create_tts, llm_label
from vap.agent.tools import AgentTools, CallState, tools_schema
from vap.clinic.scheduling import Clinic
from vap.config import Settings
from vap.store.db import Store

VAD_STOP_SECS = 0.2


class ServiceSet:
    """STT/LLM/TTS for one call. Injectable so tests can use fakes."""

    def __init__(self, stt: STTService, llm: LLMService, tts: TTSService):
        self.stt = stt
        self.llm = llm
        self.tts = tts


ServiceFactory = Callable[[Settings, str], ServiceSet]


def default_services(settings: Settings, system: str) -> ServiceSet:
    return ServiceSet(create_stt(settings), create_llm(settings, system), create_tts(settings))


async def run_call(
    *,
    transport: BaseTransport,
    state: CallState,
    settings: Settings,
    store: Store,
    clinic: Clinic,
    services: ServiceFactory = default_services,
    extra_processors: list[FrameProcessor] | None = None,
    extra_observers: list[BaseObserver] | None = None,
    on_end: Callable[[CallState], Awaitable[None]] | None = None,
) -> CallState:
    call_id = state.call_id
    today = clinic.clock.today()
    svc = services(settings, system_prompt(today))

    tools = AgentTools(clinic, store, state)
    tools.register(svc.llm)

    context = LLMContext(tools=tools_schema())
    context.add_message({"role": "assistant", "content": GREETING})

    user_agg, assistant_agg = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=VAD_STOP_SECS)),
        ),
    )

    def save_turn(rec: dict) -> None:
        store.add_turn(call_id, **rec)
        if rec.get("user_text"):
            store.add_transcript(call_id, "user", rec["user_text"])
        if rec.get("bot_text"):
            store.add_transcript(call_id, "assistant", rec["bot_text"])
        logger.info(
            f"Call {call_id} turn {rec['idx']}: ttfa={rec['ttfa_ms']}ms "
            f"stt={rec['stt_ms']} llm={rec['llm_ttft_ms']} tts={rec['tts_ttfb_ms']}"
            f"{' (interrupted)' if rec['interrupted'] else ''}"
        )

    latency = TurnLatencyObserver(on_turn=save_turn)

    pipeline = Pipeline(
        [
            transport.input(),
            *(extra_processors or []),
            svc.stt,
            user_agg,
            svc.llm,
            svc.tts,
            transport.output(),
            assistant_agg,
        ]
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=settings.pipeline_in_sample_rate,
            audio_out_sample_rate=8000,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=[latency, *(extra_observers or [])],
        idle_timeout_secs=120,
    )

    store.update_call(
        call_id, llm=llm_label(settings), stt=settings.stt_model, tts=settings.tts_voice
    )
    started = time.time()

    @transport.event_handler("on_client_connected")
    async def _connected(_transport, _uuid):
        latency.start_greeting()
        # Fixed greeting via TTS only: no LLM round trip before the first words.
        await worker.queue_frames([TTSSpeakFrame(GREETING, append_to_context=False)])

    @transport.event_handler("on_client_disconnected")
    async def _disconnected(_transport, reason):
        logger.info(f"Call {call_id}: caller side closed ({reason})")
        if state.ended_by is None:
            state.ended_by = "caller"
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=False)
    try:
        await runner.add_workers(worker)
        await runner.run()
    finally:
        latency.flush()
        store.update_call(
            call_id,
            ended_at=time.time(),
            end_reason=state.ended_by or "unknown",
            next_action=state.next_action,
            transfer_to=state.transfer_to,
        )
        logger.info(
            f"Call {call_id} finished after {time.time() - started:.1f}s ({state.ended_by})"
        )
        if on_end:
            await on_end(state)
    return state


__all__ = ["Frame", "ServiceSet", "default_services", "run_call"]
