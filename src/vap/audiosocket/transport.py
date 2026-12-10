"""Pipecat transport for Asterisk AudioSocket.

Pipecat (1.18) ships WebSocket, WebRTC, Daily, LiveKit and SIP transports but
none for AudioSocket, so this module provides one. One TCP connection carries
one call; the agent server accepts the connection, reads the UUID message,
then builds an :class:`AudioSocketTransport` around the stream and runs a
pipeline on it.

Audio formats
-------------
AudioSocket audio is always 8 kHz signed-linear mono in 20 ms frames.

* Input: Asterisk -> transport. Frames are optionally upsampled to
  ``pipeline_in_sample_rate`` (e.g. 16 kHz) with a streaming resampler before
  they enter the pipeline, so VAD, turn detection and STT run at the rate the
  STT benchmark showed works best (see README, "STT at 8 kHz").
* Output: pipeline -> Asterisk. Pipecat's output transport already resamples
  TTS audio (24 kHz etc.) down to the transport rate, which is fixed at 8 kHz
  here, and chunks it into 20 ms (320-byte) frames.

Pacing
------
Asterisk writes whatever it receives on the socket straight to the channel,
so sending TTS audio faster than real time would overrun the caller's jitter
buffer. Output frames are therefore paced on a monotonic clock, 20 ms apart.
Pacing also keeps barge-in tight: at most one frame is "in flight" when an
interruption arrives, instead of seconds of pre-sent audio.

Keepalive
---------
Asterisk 22's AudioSocket() hangs up after 2 s with no frames in either
direction. RTP from a phone normally keeps it busy, but not a caller on mute
with silence suppression, or a local channel. When the employee has nothing
to say, a 20 ms frame of silence goes out every half second.
"""

from __future__ import annotations

import asyncio
import time
import uuid

from loguru import logger
from pipecat.audio.dtmf.types import KeypadEntry
from pipecat.audio.utils import create_stream_resampler
from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    InputDTMFFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
    StartFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.transports.base_input import BaseInputTransport
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import BaseTransport, TransportParams

from vap.audiosocket import protocol
from vap.audiosocket.protocol import Kind

AUDIOSOCKET_RATE = protocol.SAMPLE_RATE


class AudioSocketParams(TransportParams):
    """Transport parameters.

    ``pipeline_in_sample_rate``: rate audio is delivered to the pipeline at.
    8000 passes telephony audio through untouched; 16000 upsamples it.
    """

    pipeline_in_sample_rate: int = AUDIOSOCKET_RATE


KEEPALIVE_S = 0.5
SILENCE_FRAME = b"\x00" * protocol.FRAME_BYTES


class AudioSocketConnection:
    """The TCP stream of one AudioSocket session, shared by input and output."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        call_uuid: uuid.UUID,
    ):
        self.reader = reader
        self.writer = writer
        self.call_uuid = call_uuid
        self._closed = False
        self._write_lock = asyncio.Lock()
        self._last_send = time.monotonic()
        self._keepalive: asyncio.Task | None = None

    def start_keepalive(self) -> None:
        """Silence every half second while nothing else is sent (see Keepalive).
        Starts at accept time: building the pipeline can take longer than 2 s."""
        if self._keepalive is None:
            self._keepalive = asyncio.create_task(self._keepalive_loop())

    async def _keepalive_loop(self) -> None:
        while not self.closed:
            await asyncio.sleep(KEEPALIVE_S)
            if time.monotonic() - self._last_send >= KEEPALIVE_S:
                await self.send(protocol.encode_audio(SILENCE_FRAME))

    @property
    def closed(self) -> bool:
        return self._closed or self.writer.is_closing()

    async def send(self, data: bytes) -> bool:
        if self.closed:
            return False
        try:
            async with self._write_lock:
                self.writer.write(data)
                await self.writer.drain()
            self._last_send = time.monotonic()
            return True
        except (ConnectionError, OSError) as e:
            logger.debug(f"AudioSocket {self.call_uuid}: send failed ({e})")
            self._closed = True
            return False

    async def hangup(self):
        """Ask Asterisk to end the AudioSocket session, then close the socket."""
        if self.closed:
            return
        await self.send(protocol.encode_hangup())
        await self.close()

    async def close(self):
        if self._keepalive and self._keepalive is not asyncio.current_task():
            self._keepalive.cancel()
        if self._closed:
            return
        self._closed = True
        try:
            self.writer.close()
            await asyncio.wait_for(self.writer.wait_closed(), timeout=2)
        except (TimeoutError, ConnectionError, OSError):
            pass


class AudioSocketInputTransport(BaseInputTransport):
    def __init__(
        self,
        transport: AudioSocketTransport,
        conn: AudioSocketConnection,
        params: AudioSocketParams,
        **kwargs,
    ):
        super().__init__(params, **kwargs)
        self._transport = transport
        self._conn = conn
        self._params = params
        self._receive_task: asyncio.Task | None = None
        self._resampler = create_stream_resampler()

    async def start(self, frame: StartFrame):
        await super().start(frame)
        await self._transport._on_client_connected()
        if not self._receive_task:
            self._receive_task = self.create_task(self._receive_loop())
        await self.set_transport_ready(frame)

    async def stop(self, frame: EndFrame):
        await super().stop(frame)
        await self._stop_receiving()

    async def cancel(self, frame: CancelFrame):
        await super().cancel(frame)
        await self._stop_receiving()

    async def cleanup(self):
        await super().cleanup()
        await self._stop_receiving()

    async def _stop_receiving(self):
        if self._receive_task:
            await self.cancel_task(self._receive_task)
            self._receive_task = None

    async def _receive_loop(self):
        out_rate = self._params.pipeline_in_sample_rate
        reason = "eof"
        try:
            while True:
                msg = await protocol.read_message(self._conn.reader)
                if msg is None:
                    break
                if msg.kind == Kind.AUDIO:
                    audio = msg.payload
                    if out_rate != AUDIOSOCKET_RATE:
                        audio = await self._resampler.resample(audio, AUDIOSOCKET_RATE, out_rate)
                    if audio:
                        await self.push_audio_frame(
                            InputAudioRawFrame(audio=audio, sample_rate=out_rate, num_channels=1)
                        )
                elif msg.kind == Kind.DTMF:
                    digit = msg.digit
                    try:
                        entry = KeypadEntry(digit)
                    except ValueError:
                        logger.warning(f"AudioSocket: ignoring unknown DTMF {digit!r}")
                        continue
                    logger.info(f"AudioSocket {self._conn.call_uuid}: DTMF {digit}")
                    await self.push_frame(InputDTMFFrame(button=entry))
                elif msg.kind == Kind.HANGUP:
                    reason = "hangup"
                    break
                elif msg.kind == Kind.ERROR:
                    code = msg.payload[0] if msg.payload else -1
                    logger.warning(f"AudioSocket {self._conn.call_uuid}: error code {code}")
                    reason = f"error:{code}"
                    break
                else:
                    logger.debug(f"AudioSocket: ignoring message kind {msg.kind:#x}")
        except protocol.ProtocolError as e:
            reason = f"protocol:{e}"
            logger.warning(f"AudioSocket {self._conn.call_uuid}: {e}")
        except (ConnectionError, OSError) as e:
            reason = f"socket:{e.__class__.__name__}"
        await self._conn.close()
        await self._transport._on_client_disconnected(reason)


class AudioSocketOutputTransport(BaseOutputTransport):
    def __init__(
        self,
        transport: AudioSocketTransport,
        conn: AudioSocketConnection,
        params: AudioSocketParams,
        **kwargs,
    ):
        super().__init__(params, **kwargs)
        self._transport = transport
        self._conn = conn
        self._params = params
        self._frame_interval = protocol.FRAME_MS / 1000
        self._next_send_time = 0.0
        self._pending = bytearray()

    async def start(self, frame: StartFrame):
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def stop(self, frame: EndFrame):
        # The base class drains queued audio before returning, so a goodbye
        # message is fully played before Asterisk is told to hang up.
        await super().stop(frame)
        await self._flush_pending()
        await self._conn.hangup()

    async def cancel(self, frame: CancelFrame):
        await super().cancel(frame)
        await self._conn.close()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, InterruptionFrame):
            # Barge-in: drop any partial frame and restart the pacing clock.
            self._pending.clear()
            self._next_send_time = 0.0

    async def write_audio_frame(self, frame: OutputAudioRawFrame) -> bool:
        if self._conn.closed:
            return False
        self._pending.extend(frame.audio)
        while len(self._pending) >= protocol.FRAME_BYTES:
            chunk = bytes(self._pending[: protocol.FRAME_BYTES])
            del self._pending[: protocol.FRAME_BYTES]
            if not await self._send_paced(chunk):
                return False
        return True

    async def _flush_pending(self):
        if self._pending and not self._conn.closed:
            chunk = bytes(self._pending).ljust(protocol.FRAME_BYTES, b"\x00")
            self._pending.clear()
            await self._send_paced(chunk)

    async def _send_paced(self, chunk: bytes) -> bool:
        now = time.monotonic()
        if self._next_send_time > now:
            await asyncio.sleep(self._next_send_time - now)
            self._next_send_time += self._frame_interval
        else:
            self._next_send_time = now + self._frame_interval
        return await self._conn.send(protocol.encode_audio(chunk))


class AudioSocketTransport(BaseTransport):
    """Bidirectional Pipecat transport over one AudioSocket connection.

    Events:
        on_client_connected(transport, call_uuid)
        on_client_disconnected(transport, reason)  -- caller hung up, socket closed
    """

    def __init__(
        self,
        conn: AudioSocketConnection,
        params: AudioSocketParams | None = None,
        input_name: str | None = None,
        output_name: str | None = None,
    ):
        super().__init__(input_name=input_name, output_name=output_name)
        params = params or AudioSocketParams()
        params.audio_in_enabled = True
        params.audio_out_enabled = True
        params.audio_in_sample_rate = params.pipeline_in_sample_rate
        params.audio_out_sample_rate = AUDIOSOCKET_RATE
        params.audio_out_10ms_chunks = protocol.FRAME_MS // 10
        self._params = params
        self._conn = conn
        self._input = AudioSocketInputTransport(self, conn, params, name=self._input_name)
        self._output = AudioSocketOutputTransport(self, conn, params, name=self._output_name)
        self._register_event_handler("on_client_connected")
        self._register_event_handler("on_client_disconnected")
        self._disconnected = False

    @property
    def call_uuid(self) -> uuid.UUID:
        return self._conn.call_uuid

    def input(self) -> AudioSocketInputTransport:
        return self._input

    def output(self) -> AudioSocketOutputTransport:
        return self._output

    async def hangup(self):
        await self._conn.hangup()

    async def _on_client_connected(self):
        await self._call_event_handler("on_client_connected", self._conn.call_uuid)

    async def _on_client_disconnected(self, reason: str):
        if self._disconnected:
            return
        self._disconnected = True
        await self._call_event_handler("on_client_disconnected", reason)
