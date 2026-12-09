import asyncio
import uuid

import pytest

from vap.audiosocket import protocol
from vap.audiosocket.protocol import Kind


def test_encode_header_layout():
    msg = protocol.encode_audio(b"\x01\x02" * 160)
    assert msg[0] == 0x10
    assert int.from_bytes(msg[1:3], "big") == 320
    assert len(msg) == 323


def test_roundtrip_parse_stream_partial():
    u = uuid.uuid4()
    data = (
        protocol.encode_uuid(u)
        + protocol.encode_dtmf("5")
        + protocol.encode_audio(b"\x00" * 320)
        + protocol.encode_hangup()
    )
    msgs, rest = protocol.parse_stream(data[:-2])  # cut inside the last header
    assert [m.kind for m in msgs] == [Kind.UUID, Kind.DTMF, Kind.AUDIO]
    assert msgs[0].uuid == u
    assert msgs[1].digit == "5"
    msgs2, rest2 = protocol.parse_stream(rest + data[-2:])
    assert [m.kind for m in msgs2] == [Kind.HANGUP]
    assert rest2 == b""


async def test_read_message_eof_and_truncation():
    r = asyncio.StreamReader()
    r.feed_data(protocol.encode_dtmf("#"))
    r.feed_eof()
    m = await protocol.read_message(r)
    assert m.digit == "#"
    assert await protocol.read_message(r) is None

    r2 = asyncio.StreamReader()
    r2.feed_data(protocol.encode_audio(b"\x00" * 320)[:100])
    r2.feed_eof()
    with pytest.raises(protocol.ProtocolError):
        await protocol.read_message(r2)


def test_payload_limit():
    with pytest.raises(protocol.ProtocolError):
        protocol.encode(Kind.AUDIO, b"\x00" * 70000)
