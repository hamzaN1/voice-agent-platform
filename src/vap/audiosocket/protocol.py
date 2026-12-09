"""Asterisk AudioSocket wire protocol.

AudioSocket is a minimal TCP protocol (Asterisk ``app_audiosocket`` /
``res_audiosocket``). Every message is a 3-byte header followed by a payload:

    +--------+----------------+-----------------+
    | kind   | length (u16 BE)| payload         |
    | 1 byte | 2 bytes        | ``length`` bytes|
    +--------+----------------+-----------------+

Kinds used here:

* ``0x00`` hangup: either side ends the session (no payload).
* ``0x01`` UUID: first message from Asterisk, 16-byte binary UUID that the
  dialplan passed to ``AudioSocket()``. Used to look up the call.
* ``0x03`` DTMF: one ASCII digit pressed by the caller.
* ``0x10`` audio: signed 16-bit little-endian mono PCM at 8 kHz ("slin").
  Asterisk sends 20 ms frames (320 bytes); we send the same size back.
* ``0xff`` error: 1-byte error code from Asterisk.
"""

from __future__ import annotations

import asyncio
import struct
import uuid
from dataclasses import dataclass
from enum import IntEnum

SAMPLE_RATE = 8000
SAMPLE_WIDTH = 2
FRAME_MS = 20
FRAME_BYTES = SAMPLE_RATE * SAMPLE_WIDTH * FRAME_MS // 1000  # 320
MAX_PAYLOAD = 0xFFFF

_HEADER = struct.Struct("!BH")


class Kind(IntEnum):
    HANGUP = 0x00
    UUID = 0x01
    DTMF = 0x03
    AUDIO = 0x10
    ERROR = 0xFF


class ProtocolError(Exception):
    """Raised on malformed AudioSocket data."""


@dataclass(frozen=True, slots=True)
class Message:
    kind: int
    payload: bytes = b""

    @property
    def uuid(self) -> uuid.UUID:
        if self.kind != Kind.UUID or len(self.payload) != 16:
            raise ProtocolError(f"not a UUID message: kind={self.kind:#x} len={len(self.payload)}")
        return uuid.UUID(bytes=self.payload)

    @property
    def digit(self) -> str:
        if self.kind != Kind.DTMF or len(self.payload) != 1:
            raise ProtocolError("not a DTMF message")
        return self.payload.decode("ascii")


def encode(kind: int, payload: bytes = b"") -> bytes:
    if len(payload) > MAX_PAYLOAD:
        raise ProtocolError(f"payload too large: {len(payload)}")
    return _HEADER.pack(kind, len(payload)) + payload


def encode_audio(pcm: bytes) -> bytes:
    return encode(Kind.AUDIO, pcm)


def encode_uuid(value: uuid.UUID) -> bytes:
    return encode(Kind.UUID, value.bytes)


def encode_dtmf(digit: str) -> bytes:
    return encode(Kind.DTMF, digit.encode("ascii"))


def encode_hangup() -> bytes:
    return encode(Kind.HANGUP)


async def read_message(reader: asyncio.StreamReader) -> Message | None:
    """Read one message. Returns ``None`` on a clean EOF between messages."""
    try:
        header = await reader.readexactly(_HEADER.size)
    except asyncio.IncompleteReadError as e:
        if not e.partial:
            return None
        raise ProtocolError("connection closed mid-header") from e
    kind, length = _HEADER.unpack(header)
    try:
        payload = await reader.readexactly(length) if length else b""
    except asyncio.IncompleteReadError as e:
        raise ProtocolError("connection closed mid-payload") from e
    return Message(kind, payload)


def parse_stream(buf: bytes) -> tuple[list[Message], bytes]:
    """Parse as many whole messages as ``buf`` holds; return them and the rest."""
    out: list[Message] = []
    view = memoryview(buf)
    pos = 0
    while len(view) - pos >= _HEADER.size:
        kind, length = _HEADER.unpack_from(view, pos)
        end = pos + _HEADER.size + length
        if end > len(view):
            break
        out.append(Message(kind, bytes(view[pos + _HEADER.size : end])))
        pos = end
    return out, bytes(view[pos:])
