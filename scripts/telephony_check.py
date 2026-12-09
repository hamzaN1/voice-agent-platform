"""Verify two-way audio through the full telephony path, without a softphone.

    this script (caller) ─AudioSocket─► Asterisk ─SIP/RTP (ulaw, loopback)─► Asterisk
        ─AudioSocket─► agent (echo pipeline, ext 7001) ─► back the same way

It originates a call over ARI from the ``sim-out`` PJSIP endpoint to 7001,
plays a chirp, records what comes back, and reports the round-trip delay and
similarity. Needs Asterisk (docker compose) and the agent running.

    python scripts/telephony_check.py [--extension 7001]
    # via the test softphone (scripts/softphone_sim), e.g. Asterisk's echo on 600:
    python scripts/telephony_check.py --ari-port 8189 --endpoint PJSIP/600@pbx --context phone-out
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid

import numpy as np

from vap.audiosocket import protocol
from vap.audiosocket.protocol import Kind
from vap.config import get_settings
from vap.telephony.ari import AriClient

RATE = 8000


def chirp(seconds: float = 2.0) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    f0, f1 = 300, 3000
    phase = 2 * np.pi * (f0 * t + (f1 - f0) / (2 * seconds) * t**2)
    return (np.sin(phase) * 9000).astype(np.int16)


async def main(
    extension: str, listen_port: int, endpoint: str, context: str, ari_port: int | None
) -> int:
    settings = get_settings()
    if ari_port:
        settings = settings.model_copy(update={"ari_port": ari_port})
    sim_uuid = uuid.uuid4()
    sent = chirp()
    received = bytearray()
    rx_times: list[float] = []  # arrival time of each received 20 ms frame
    chirp_sent_at: list[float] = []
    connected = asyncio.Event()
    done = asyncio.Event()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        first = await protocol.read_message(reader)
        assert first and first.kind == Kind.UUID, first
        connected.set()

        async def reader_task():
            while True:
                m = await protocol.read_message(reader)
                if m is None or m.kind == Kind.HANGUP:
                    break
                if m.kind == Kind.AUDIO:
                    received.extend(m.payload)
                    rx_times.append(asyncio.get_running_loop().time())

        rt = asyncio.create_task(reader_task())
        # 1 s of silence first so the call settles, then the chirp, then silence.
        silence = np.zeros(RATE, dtype=np.int16)
        pcm = np.concatenate([silence, sent, silence, silence]).tobytes()
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        for i in range(0, len(pcm), protocol.FRAME_BYTES):
            if i == RATE * 2:  # first chirp sample (after 1 s of silence)
                chirp_sent_at.append(loop.time())
            writer.write(protocol.encode_audio(pcm[i : i + protocol.FRAME_BYTES]))
            await writer.drain()
            await asyncio.sleep(max(0, t0 + (i // protocol.FRAME_BYTES + 1) * 0.02 - loop.time()))
        writer.write(protocol.encode_hangup())
        await writer.drain()
        await asyncio.sleep(0.3)
        rt.cancel()
        writer.close()
        done.set()

    server = await asyncio.start_server(handle, "127.0.0.1", listen_port)
    ari = AriClient(settings)
    try:
        info = await ari.info()
        print(f"ARI ok: Asterisk {info.get('system', {}).get('version')}")
        ch = await ari.originate(
            endpoint=endpoint or f"PJSIP/{extension}@sim-out",
            context=context,
            variables={
                "SIM_UUID": str(sim_uuid),
                "SIM_AUDIOSOCKET": f"127.0.0.1:{listen_port}",
            },
        )
        print(f"Originated {ch['name']}")
        await asyncio.wait_for(connected.wait(), 15)
        await asyncio.wait_for(done.wait(), 30)
    finally:
        await ari.close()
        server.close()

    rx = np.frombuffer(bytes(received), dtype=np.int16).astype(float)
    print(f"Sent {len(sent) / RATE:.1f}s chirp, received {len(rx) / RATE:.2f}s of audio")
    if len(rx) < RATE:
        print("FAIL: no audio came back (one-way or no audio)")
        return 1
    ref = sent.astype(float)
    corr = np.correlate(rx, ref, mode="valid")
    lag = int(np.argmax(np.abs(corr)))
    seg = rx[lag : lag + len(ref)]
    sim = float(np.dot(seg, ref) / (np.linalg.norm(seg) * np.linalg.norm(ref) + 1e-9))
    # Arrival time of the frame holding the chirp's first sample, vs. send time.
    frame_idx = lag // (protocol.FRAME_BYTES // 2)
    delay_ms = (rx_times[frame_idx] - chirp_sent_at[0]) * 1000
    rms = float(np.sqrt(np.mean(seg**2)))
    print(f"Echo found: round-trip delay {delay_ms:.0f} ms, similarity {sim:.4f}, rms {rms:.0f}")
    ok = abs(sim) > 0.5
    print("PASS: two-way audio works" if ok else "FAIL: audio returned but does not match")
    return 0 if ok else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--extension", default="7001")
    ap.add_argument("--port", type=int, default=9094, help="local AudioSocket listen port")
    ap.add_argument("--endpoint", default="", help="dial string (default PJSIP/<ext>@sim-out)")
    ap.add_argument("--context", default="sim-originate")
    ap.add_argument("--ari-port", type=int, default=None, help="ARI of the originating Asterisk")
    a = ap.parse_args()
    sys.exit(asyncio.run(main(a.extension, a.port, a.endpoint, a.context, a.ari_port)))
