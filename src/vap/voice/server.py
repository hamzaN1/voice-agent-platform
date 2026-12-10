"""Voice runtime: AudioSocket (phone) + WebRTC (browser test calls) + dialplan API.

Phone call flow
---------------
1. A call to 7xxx reaches ``[employee]`` in the dialplan, which calls
   ``GET /asterisk/call-start?exten=7xxx`` (func_curl). We route the extension
   to its workspace and employee, load the published version, create the
   conversation and return its id ("" if nobody answers that number).
2. The dialplan runs ``AudioSocket(<id>, voice:9093)``. Asterisk connects,
   sends the id, then streams 8 kHz audio; we run the employee's pipeline.
3. When AudioSocket returns, the dialplan asks ``GET /asterisk/call-next``:
   ``hangup`` or ``transfer:<number>``.
4. The hangup handler reports the cause to ``GET /asterisk/call-end``.

Browser test calls: the API signs a short-lived token for (workspace,
employee, draft|published); the browser posts its WebRTC offer with it to
``POST /voice/webrtc/offer``.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from dataclasses import dataclass

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from loguru import logger
from pydantic import BaseModel
from sqlalchemy import update

from vap.audiosocket import protocol
from vap.audiosocket.transport import AudioSocketConnection, AudioSocketParams, AudioSocketTransport
from vap.config import Settings, get_settings
from vap.core import tokens
from vap.core.db import tenant_session
from vap.models import Conversation
from vap.voice.bot import PHONE_RATES, WEB_RATES, ServiceFactory, default_services, run_call
from vap.voice.providers import providers_configured
from vap.voice.recorder import queue_analysis
from vap.voice.setup import (
    CallSetup,
    load_draft,
    load_published,
    route_extension,
    start_conversation,
)
from vap.voice.tools import CallState

DIAG_ECHO_EXTEN = "601"
PENDING_TTL_S = 60


MAX_RESUMES = 2  # unanswered transfers per call before giving up
RESUME_WAIT_S = 5.0


@dataclass
class Pending:
    setup: CallSetup
    created: float
    state: CallState | None = None  # set when a call comes back from a transfer


async def run_echo(transport: AudioSocketTransport, call_id: str) -> None:
    """Diagnostic call: loop the caller's audio straight back (extension 601)."""
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker
    from pipecat.workers.runner import WorkerRunner

    from vap.voice.diagnostics import EchoProcessor

    worker = PipelineWorker(
        Pipeline([transport.input(), EchoProcessor(), transport.output()]),
        params=PipelineParams(audio_in_sample_rate=8000, audio_out_sample_rate=8000),
        idle_timeout_secs=120,
    )

    @transport.event_handler("on_client_disconnected")
    async def _gone(_t, _reason):
        await worker.cancel()

    logger.info(f"Echo diagnostic call {call_id}")
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    await runner.run()


class WebRTCOffer(BaseModel):
    token: str
    sdp: str
    type: str
    pc_id: str | None = None
    restart_pc: bool | None = None


class VoiceServer:
    def __init__(self, settings: Settings, services: ServiceFactory = default_services):
        self.settings = settings
        self.services = services
        self.pending: dict[str, Pending] = {}  # conversation id -> setup, until audio connects
        self.echo_calls: set[str] = set()
        self.states: dict[str, CallState] = {}
        self.setups: dict[str, CallSetup] = {}  # kept with states, for resuming a call
        self.tasks: set[asyncio.Task] = set()
        self._webrtc = None
        self.api = self._build_api()
        self._tcp: asyncio.Server | None = None

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    def _expire_pending(self) -> None:
        now = time.monotonic()
        for k in [k for k, p in self.pending.items() if now - p.created > PENDING_TTL_S]:
            self.pending.pop(k, None)

    # -- HTTP --------------------------------------------------------------------
    def _build_api(self) -> FastAPI:
        app = FastAPI(title="vap-voice")

        @app.get("/health")
        async def health():
            return {
                "ok": True,
                "active_calls": len(self.states),
                "missing_keys": providers_configured(self.settings),
            }

        @app.get("/asterisk/call-start", response_class=PlainTextResponse)
        async def call_start(
            exten: str = "",
            caller: str = "",
            channel: str = "",
            uniqueid: str = "",
            trunk: str = "",
        ):
            self._expire_pending()
            if exten == DIAG_ECHO_EXTEN:
                call_id = str(uuid.uuid4())
                self.echo_calls.add(call_id)
                return call_id
            routed = await route_extension(exten, trunk=trunk)
            setup = await load_published(*routed) if routed else None
            if not setup:
                logger.info(f"call-start: nobody answers {exten}")
                return ""
            if channel.startswith("PJSIP/sim-in"):
                setup.channel = "simulation"
            await start_conversation(
                setup,
                from_number=caller or None,
                to_number=exten,
                asterisk_uniqueid=uniqueid or None,
                meta={"sip_channel": channel, **({"trunk": trunk} if trunk else {})},
            )
            cid = str(setup.conversation_id)
            self.pending[cid] = Pending(setup, time.monotonic())
            logger.info(f"call-start {cid}: {exten} from {caller} -> {setup.employee_name}")
            return cid

        @app.get("/asterisk/call-next", response_class=PlainTextResponse)
        async def call_next(uuid: str):
            state = self.states.get(uuid)
            return state.next_action if state else "hangup"

        @app.get("/asterisk/transfer-failed", response_class=PlainTextResponse)
        async def transfer_failed(uuid: str, status: str = ""):
            """Dial() ended unanswered: put the caller back with the employee.

            Returns the conversation id to reconnect AudioSocket with, or ""
            (the dialplan then plays "nobody is available" and hangs up).
            """
            state, setup = self.states.get(uuid), self.setups.get(uuid)
            # The socket closes before the pipeline has finished saving, and a
            # Dial() that fails at once (unregistered phone) reports back within
            # milliseconds: let the first leg finish before resuming.
            for _ in range(int(RESUME_WAIT_S / 0.05)):
                if not state or not state.active:
                    break
                await asyncio.sleep(0.05)
            if not state or not setup or state.active or state.resumes >= MAX_RESUMES:
                return ""
            label = state.transfer_label
            state.transfer_failed(status.upper())
            self.pending[uuid] = Pending(setup, time.monotonic(), state)
            logger.info(f"Conversation {uuid}: transfer to {label} {status}, back to the employee")
            return uuid

        @app.get("/asterisk/call-end", response_class=PlainTextResponse)
        async def call_end(uuid: str, cause: str = ""):
            pending = self.pending.pop(uuid, None)
            setup = pending.setup if pending else self.setups.get(uuid)
            state = self.states.get(uuid)
            if setup is None:
                return "ok"
            async with tenant_session(workspace_id=setup.workspace_id) as s:
                await s.execute(
                    update(Conversation)
                    .where(Conversation.id == uuid)
                    .values(hangup_cause=cause or None)
                )
            # Transferred calls are analysed here, once the transfer has played out.
            if state and not state.active and state.next_action.startswith("transfer:"):
                await queue_analysis(setup.workspace_id, setup.conversation_id)
            return "ok"

        @app.post("/voice/webrtc/offer")
        async def webrtc_offer(offer: WebRTCOffer):
            try:
                claims = tokens.verify(offer.token)
            except tokens.TokenError as e:
                raise HTTPException(401, str(e)) from None
            if claims.get("kind") != "test_call":
                raise HTTPException(401, "Wrong token kind")
            missing = providers_configured(self.settings)
            if missing:
                raise HTTPException(503, f"Voice providers not configured: {', '.join(missing)}")
            ws_id, emp_id = uuid.UUID(claims["ws"]), uuid.UUID(claims["emp"])
            if claims.get("target") == "published":
                setup = await load_published(ws_id, emp_id)
            else:
                setup = await load_draft(ws_id, emp_id)
            if not setup:
                raise HTTPException(409, "This employee has nothing to test yet")
            setup.channel = "webcall"
            await start_conversation(setup, meta={"started_by": claims.get("user")})
            answer = await self._webrtc_connect(offer, setup)
            return {**answer, "conversation_id": str(setup.conversation_id)}

        return app

    async def _webrtc_connect(self, offer: WebRTCOffer, setup: CallSetup) -> dict:
        from pipecat.transports.base_transport import TransportParams
        from pipecat.transports.smallwebrtc.request_handler import (
            SmallWebRTCRequest,
            SmallWebRTCRequestHandler,
        )
        from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport

        if self._webrtc is None:
            self._webrtc = SmallWebRTCRequestHandler()

        async def on_connection(connection):
            transport = SmallWebRTCTransport(
                webrtc_connection=connection,
                params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
            )
            self._spawn(self._run(transport, setup, WEB_RATES))

        answer = await self._webrtc.handle_web_request(
            SmallWebRTCRequest(sdp=offer.sdp, type=offer.type, pc_id=offer.pc_id),
            on_connection,
        )
        if not answer:
            raise HTTPException(500, "WebRTC negotiation failed")
        return answer

    async def _run(self, transport, setup: CallSetup, rates, state: CallState | None = None):
        cid = str(setup.conversation_id)
        state = state or CallState()
        self.states[cid] = state
        self.setups[cid] = setup
        try:
            await run_call(
                transport=transport,
                setup=setup,
                settings=self.settings,
                rates=rates,
                state=state,
                services=self.services,
            )
        except Exception:
            logger.exception(f"Conversation {cid} crashed")
        finally:
            # Keep the state for the dialplan's call-next, and through a transfer's
            # ringing in case it comes back unanswered.
            keep = 30 + (60 if state.next_action.startswith("transfer:") else 0)
            asyncio.get_running_loop().call_later(keep, self._forget, cid, state)

    def _forget(self, cid: str, state: CallState) -> None:
        if self.states.get(cid) is state and not state.active and cid not in self.pending:
            self.states.pop(cid, None)
            self.setups.pop(cid, None)

    # -- AudioSocket --------------------------------------------------------------
    async def handle_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        peer = writer.get_extra_info("peername")
        try:
            first = await asyncio.wait_for(protocol.read_message(reader), timeout=5)
        except (TimeoutError, protocol.ProtocolError) as e:
            logger.warning(f"AudioSocket {peer}: no UUID message ({e})")
            writer.close()
            return
        if first is None or first.kind != protocol.Kind.UUID:
            logger.warning(f"AudioSocket {peer}: expected UUID, got {first}")
            writer.close()
            return
        call_id = str(first.uuid)
        conn = AudioSocketConnection(reader, writer, first.uuid)
        conn.start_keepalive()
        transport = AudioSocketTransport(
            conn,
            AudioSocketParams(pipeline_in_sample_rate=self.settings.pipeline_in_sample_rate),
        )
        try:
            if call_id in self.echo_calls:
                self.echo_calls.discard(call_id)
                await run_echo(transport, call_id)
                return
            pending = self.pending.pop(call_id, None)
            if not pending:
                logger.warning(f"AudioSocket {peer}: unknown call {call_id}")
                return
            await self._run(transport, pending.setup, PHONE_RATES, pending.state)
        finally:
            await conn.close()

    async def start(self):
        s = self.settings
        self._tcp = await asyncio.start_server(
            self.handle_connection, s.agent_bind, s.agent_audiosocket_port
        )
        logger.info(f"AudioSocket listening on {s.agent_bind}:{s.agent_audiosocket_port}")

    async def serve_forever(self):
        await self.start()
        config = uvicorn.Config(
            self.api,
            host=self.settings.agent_bind,
            port=self.settings.agent_http_port,
            log_level="warning",
        )
        logger.info(
            f"Voice API on http://{self.settings.agent_bind}:{self.settings.agent_http_port}"
        )
        try:
            await uvicorn.Server(config).serve()
        finally:
            if self._tcp:
                self._tcp.close()
                with contextlib.suppress(Exception):
                    await self._tcp.wait_closed()


def main():
    asyncio.run(VoiceServer(get_settings()).serve_forever())


if __name__ == "__main__":
    main()
