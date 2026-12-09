"""Place real calls through Asterisk from Python.

The far side of the call is reached over genuine SIP signalling and RTP
media: ARI originates a call from the ``sim-out`` PJSIP endpoint to Asterisk's
own SIP port (127.0.0.1), so the call arrives as a normal inbound SIP call on
``sim-in`` and runs the real dialplan (agent, recording, transfer...). Our
side of the call (the ``sim-originate`` context) is bridged to this process
with AudioSocket, so Python can talk and listen as the caller.

    SimCallServer ─AudioSocket─ [sim-out leg] ─SIP/RTP ulaw─ [sim-in leg] ─ dialplan ─ agent
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from dataclasses import dataclass, field

from loguru import logger

from vap.audiosocket import protocol
from vap.audiosocket.protocol import Kind
from vap.config import Settings
from vap.telephony.ari import AriClient


@dataclass
class SimCall:
    """Our end of one loopback call: 8 kHz slin in 20 ms frames both ways."""

    call_uuid: uuid.UUID
    channel_id: str = ""
    inbound: asyncio.Queue = field(default_factory=asyncio.Queue)  # bytes | None at end
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    _writer: asyncio.StreamWriter | None = None
    _ari: AriClient | None = None
    _clock_next: float = 0.0

    async def send_frame(self, pcm: bytes) -> bool:
        """Send one 20 ms frame, paced to real time."""
        if self.closed.is_set() or self._writer is None:
            return False
        loop = asyncio.get_running_loop()
        now = loop.time()
        if self._clock_next > now:
            await asyncio.sleep(self._clock_next - now)
            self._clock_next += 0.02
        else:
            self._clock_next = now + 0.02
        try:
            self._writer.write(protocol.encode_audio(pcm.ljust(protocol.FRAME_BYTES, b"\0")))
            await self._writer.drain()
            return True
        except (ConnectionError, OSError):
            self.closed.set()
            return False

    async def send_pcm(self, pcm: bytes) -> bool:
        for i in range(0, len(pcm), protocol.FRAME_BYTES):
            if not await self.send_frame(pcm[i : i + protocol.FRAME_BYTES]):
                return False
        return True

    async def send_silence(self, seconds: float) -> bool:
        return await self.send_pcm(b"\0" * int(seconds * 16000))

    async def send_dtmf(self, digits: str) -> None:
        if self._ari and self.channel_id:
            await self._ari.send_dtmf(self.channel_id, digits)

    async def hangup(self) -> None:
        if self.closed.is_set():
            return
        if self._writer is not None:
            with contextlib.suppress(Exception):
                self._writer.write(protocol.encode_hangup())
                await self._writer.drain()
                self._writer.close()
        self.closed.set()


class SimCallServer:
    def __init__(self, settings: Settings, host: str = "127.0.0.1", port: int = 9094):
        self.settings = settings
        self.host = host
        self.port = port
        self._pending: dict[uuid.UUID, SimCall] = {}
        self._connected: dict[uuid.UUID, asyncio.Event] = {}
        self._server: asyncio.Server | None = None
        self.ari = AriClient(settings)

    async def __aenter__(self):
        self._server = await asyncio.start_server(self._handle, self.host, self.port)
        if self.port == 0:  # ephemeral: concurrent simulation runs don't collide
            self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        if self._server:
            self._server.close()
        await self.ari.close()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        first = await protocol.read_message(reader)
        if first is None or first.kind != Kind.UUID or first.uuid not in self._pending:
            writer.close()
            return
        call = self._pending.pop(first.uuid)
        call._writer = writer
        self._connected.pop(first.uuid).set()
        try:
            while True:
                m = await protocol.read_message(reader)
                if m is None or m.kind in (Kind.HANGUP, Kind.ERROR):
                    break
                if m.kind == Kind.AUDIO:
                    call.inbound.put_nowait(m.payload)
        except (protocol.ProtocolError, ConnectionError, OSError) as e:
            logger.debug(f"SimCall {call.call_uuid}: {e}")
        call.closed.set()
        call.inbound.put_nowait(None)

    async def place_call(
        self, extension: str, caller_id: str = "Sim Caller <5550100>", answer_timeout: float = 15
    ) -> SimCall:
        call = SimCall(call_uuid=uuid.uuid4(), _ari=self.ari)
        ev = asyncio.Event()
        self._pending[call.call_uuid] = call
        self._connected[call.call_uuid] = ev
        ch = await self.ari.originate(
            endpoint=f"PJSIP/{extension}@sim-out",
            context="sim-originate",
            caller_id=caller_id,
            variables={
                "SIM_UUID": str(call.call_uuid),
                "SIM_AUDIOSOCKET": f"{self.host}:{self.port}",
            },
        )
        call.channel_id = ch["id"]
        try:
            await asyncio.wait_for(ev.wait(), answer_timeout)
        except TimeoutError:
            self._pending.pop(call.call_uuid, None)
            self._connected.pop(call.call_uuid, None)
            raise
        return call
