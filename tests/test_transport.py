"""AudioSocket transport against a fake Asterisk over a real TCP socket."""

import asyncio
import time
import uuid

import numpy as np
from pipecat.frames.frames import EndFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.workers.runner import WorkerRunner

from vap.audiosocket import protocol
from vap.audiosocket.protocol import Kind
from vap.audiosocket.transport import AudioSocketConnection, AudioSocketParams, AudioSocketTransport
from vap.voice.diagnostics import EchoProcessor


def tone(n_frames: int, rate: int = 8000, hz: float = 440.0) -> list[bytes]:
    t = np.arange(n_frames * 160) / rate
    pcm = (np.sin(2 * np.pi * hz * t) * 8000).astype("<i2").tobytes()
    return [pcm[i : i + 320] for i in range(0, len(pcm), 320)]


async def run_echo_call(pipeline_rate: int, fake_asterisk):
    """Start a server that runs an echo pipeline per connection; run fake_asterisk(r, w)."""
    done = asyncio.Event()
    result = {}

    async def handle(reader, writer):
        first = await protocol.read_message(reader)
        conn = AudioSocketConnection(reader, writer, first.uuid)
        transport = AudioSocketTransport(
            conn, AudioSocketParams(pipeline_in_sample_rate=pipeline_rate)
        )
        echo = EchoProcessor()
        worker = PipelineWorker(
            Pipeline([transport.input(), echo, transport.output()]),
            params=PipelineParams(audio_in_sample_rate=pipeline_rate, audio_out_sample_rate=8000),
        )

        @transport.event_handler("on_client_disconnected")
        async def _gone(_t, reason):
            result["reason"] = reason
            await worker.cancel()

        result["worker"] = worker
        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(worker)
        await runner.run()
        result["dtmf"] = echo.dtmf
        result["frames_in"] = echo.audio_frames
        done.set()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(protocol.encode_uuid(uuid.uuid4()))
    await fake_asterisk(reader, writer, result)
    await asyncio.wait_for(done.wait(), 10)
    server.close()
    return result


async def collect_audio(reader, seconds: float) -> tuple[bytes, list[float]]:
    audio, times = b"", []
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            m = await asyncio.wait_for(protocol.read_message(reader), end - time.monotonic())
        except TimeoutError:
            break
        if m is None:
            break
        if m.kind == Kind.AUDIO:
            assert len(m.payload) == protocol.FRAME_BYTES
            audio += m.payload
            times.append(time.monotonic())
    return audio, times


async def test_echo_roundtrip_paced_with_dtmf_and_caller_hangup():
    async def asterisk(reader, writer, result):
        for f in tone(25):  # 0.5 s of 440 Hz
            writer.write(protocol.encode_audio(f))
        writer.write(protocol.encode_dtmf("0"))
        await writer.drain()
        audio, times = await collect_audio(reader, 1.2)
        result["audio"], result["times"] = audio, times
        writer.write(protocol.encode_hangup())  # caller hangs up
        await writer.drain()
        writer.close()

    res = await run_echo_call(8000, asterisk)
    pcm = np.frombuffer(res["audio"], "<i2").astype(float)
    assert len(pcm) >= 8000 * 0.45, "echoed audio missing"
    # Dominant frequency survives the round trip.
    spec = np.abs(np.fft.rfft(pcm[:4000]))
    peak = np.fft.rfftfreq(4000, 1 / 8000)[spec.argmax()]
    assert abs(peak - 440) < 10
    # Paced near real time: ~20 ms between frames, not a burst.
    gaps = np.diff(res["times"][:20])
    assert 0.015 < float(np.median(gaps)) < 0.03
    assert res["dtmf"] == ["0"]
    assert res["reason"] == "hangup"


async def test_upsampled_pipeline_and_agent_hangup():
    async def asterisk(reader, writer, result):
        for f in tone(15, hz=300):
            writer.write(protocol.encode_audio(f))
        await writer.drain()
        await asyncio.sleep(0.6)
        await result["worker"].queue_frames([EndFrame()])
        got_hangup = False
        while True:
            m = await asyncio.wait_for(protocol.read_message(reader), 5)
            if m is None:
                break
            if m.kind == Kind.HANGUP:
                got_hangup = True
                break
        result["got_hangup"] = got_hangup
        writer.close()

    res = await run_echo_call(16000, asterisk)
    assert res["got_hangup"], "agent-side EndFrame should send an AudioSocket hangup"
    # 15 frames at 8 kHz -> 16 kHz pipeline frames (resampled 2x).
    assert res["frames_in"] >= 14


async def test_keepalive_sends_silence_while_idle():
    """Asterisk 22 drops an AudioSocket with no traffic for 2 s; we never go quiet that long."""
    got: asyncio.Queue = asyncio.Queue()

    async def handle(reader, writer):
        conn = AudioSocketConnection(reader, writer, uuid.uuid4())
        conn.start_keepalive()
        await asyncio.sleep(1.3)
        await conn.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    start = time.monotonic()
    while (m := await protocol.read_message(reader)) is not None:
        await got.put((time.monotonic() - start, m))
    server.close()
    frames = [got.get_nowait() for _ in range(got.qsize())]
    assert 2 <= len(frames) <= 3
    assert all(m.kind == Kind.AUDIO and m.payload == b"\x00" * 320 for _, m in frames)
    assert frames[0][0] < 0.7
    writer.close()
