"""Agent process: AudioSocket TCP server + a small HTTP API for the dialplan.

Call flow
---------
1. A call reaches ``[agent]`` in the dialplan, which calls
   ``GET /asterisk/call-start`` (func_curl). We create the call record and
   return a fresh UUID.
2. The dialplan runs ``AudioSocket(<uuid>, agent:9093)``. Asterisk connects,
   sends the UUID message, then streams 8 kHz audio. We start a pipeline.
3. When AudioSocket returns (we hung up, or transferred), the dialplan asks
   ``GET /asterisk/call-next`` what to do: ``hangup`` or ``transfer``.
4. The hangup handler calls ``GET /asterisk/call-end`` with the hangup cause.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from zoneinfo import ZoneInfo

import uvicorn
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from loguru import logger

from vap.agent.bot import ServiceFactory, default_services, run_call
from vap.agent.tools import CallState
from vap.audiosocket import protocol
from vap.audiosocket.transport import AudioSocketConnection, AudioSocketParams, AudioSocketTransport
from vap.clinic.scheduling import Clinic, Clock
from vap.config import Settings, get_settings
from vap.store.db import Store


async def run_echo(transport: AudioSocketTransport, call_id: str) -> None:
    """Diagnostic call: loop the caller's audio straight back (extension 7001)."""
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker
    from pipecat.workers.runner import WorkerRunner

    from vap.agent.diagnostics import EchoProcessor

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


def make_clock(settings: Settings) -> Clock:
    from datetime import date

    fake = date.fromisoformat(settings.fake_today) if settings.fake_today else None
    return Clock(ZoneInfo(settings.clinic_timezone), fake)


class AgentServer:
    def __init__(
        self,
        settings: Settings,
        store: Store | None = None,
        services: ServiceFactory = default_services,
    ):
        self.settings = settings
        self.store = store or Store(settings.db_path)
        self.clinic = Clinic(self.store, make_clock(settings))
        self.services = services
        self.active: dict[str, CallState] = {}
        self.echo_calls: set[str] = set()
        self.tasks: set[asyncio.Task] = set()
        self.api = self._build_api()
        self._tcp: asyncio.Server | None = None

    # -- HTTP API for the dialplan -------------------------------------------
    def _build_api(self) -> FastAPI:
        app = FastAPI(title="vap-agent")

        @app.get("/health")
        async def health():
            return {"ok": True, "active_calls": len(self.active)}

        @app.get("/asterisk/call-start", response_class=PlainTextResponse)
        async def call_start(
            caller: str = "", channel: str = "", uniqueid: str = "", mode: str = "agent"
        ):
            call_id = str(uuid.uuid4())
            source = "sim" if channel.startswith("PJSIP/sim-in") else "phone"
            self.store.create_call(
                call_id,
                caller=caller,
                channel=channel,
                asterisk_id=uniqueid,
                source=source,
                meta={"mode": mode},
            )
            if mode == "echo":
                self.echo_calls.add(call_id)
            self.store.add_event(call_id, "call_start", {"caller": caller, "channel": channel})
            logger.info(f"call-start {call_id} caller={caller} channel={channel}")
            return call_id

        @app.get("/asterisk/call-next", response_class=PlainTextResponse)
        async def call_next(uuid: str):
            state = self.active.get(uuid)
            if state:
                return state.next_action
            call = self.store.get_call(uuid)
            return (call or {}).get("next_action") or "hangup"

        @app.get("/asterisk/call-end", response_class=PlainTextResponse)
        async def call_end(uuid: str, cause: str = ""):
            self.store.update_call(uuid, hangup_cause=cause)
            self.store.add_event(uuid, "call_end", {"cause": cause})
            return "ok"

        return app

    # -- AudioSocket -------------------------------------------------------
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
        call_uuid = first.uuid
        call_id = str(call_uuid)
        if not self.store.get_call(call_id):
            self.store.create_call(call_id, source="phone")
        logger.info(f"AudioSocket connected: call {call_id} from {peer}")

        conn = AudioSocketConnection(reader, writer, call_uuid)
        transport = AudioSocketTransport(
            conn,
            AudioSocketParams(pipeline_in_sample_rate=self.settings.pipeline_in_sample_rate),
        )
        if call_id in self.echo_calls:
            self.echo_calls.discard(call_id)
            await run_echo(transport, call_id)
            return
        state = CallState(call_id=call_id)
        self.active[call_id] = state
        try:
            await run_call(
                transport=transport,
                state=state,
                settings=self.settings,
                store=self.store,
                clinic=self.clinic,
                services=self.services,
            )
        except Exception:
            logger.exception(f"Call {call_id} crashed")
            self.store.update_call(call_id, end_reason="error")
        finally:
            await conn.close()
            # Keep the state briefly: the dialplan asks call-next right after.
            asyncio.get_running_loop().call_later(30, self.active.pop, call_id, None)

    async def start(self):
        s = self.settings
        n = self.clinic.store.conn
        with n() as c:
            empty = c.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == 0
        if empty:
            logger.info(f"Seeded {self.clinic.seed()} fictional appointments")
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
        http = uvicorn.Server(config)
        logger.info(
            f"Agent API on http://{self.settings.agent_bind}:{self.settings.agent_http_port}"
        )
        try:
            await http.serve()
        finally:
            if self._tcp:
                self._tcp.close()
                with contextlib.suppress(Exception):
                    await self._tcp.wait_closed()


def main():
    asyncio.run(AgentServer(get_settings()).serve_forever())


if __name__ == "__main__":
    main()
