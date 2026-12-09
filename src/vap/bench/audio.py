"""Audio helpers for telephony-quality experiments: resampling and G.711 mu-law."""

from __future__ import annotations

import io
import wave

import numpy as np
import soxr

MU = 255.0


def resample(pcm: np.ndarray, in_rate: int, out_rate: int) -> np.ndarray:
    if in_rate == out_rate:
        return pcm.astype(np.int16)
    out = soxr.resample(pcm.astype(np.float32) / 32768.0, in_rate, out_rate, quality="HQ")
    return np.clip(out * 32768.0, -32768, 32767).astype(np.int16)


def mulaw_roundtrip(pcm: np.ndarray) -> np.ndarray:
    """Encode to 8-bit G.711 mu-law and decode back (the quantization a phone call adds).

    Continuous mu-law companding quantized to 256 levels: equivalent in effect
    to the segmented G.711 tables, used here only as a sanity check against the
    real Asterisk path.
    """
    x = pcm.astype(np.float64) / 32768.0
    y = np.sign(x) * np.log1p(MU * np.abs(x)) / np.log1p(MU)
    q = np.round((y + 1) / 2 * 255) / 255 * 2 - 1
    out = np.sign(q) * (np.power(1 + MU, np.abs(q)) - 1) / MU
    return np.clip(out * 32768.0, -32768, 32767).astype(np.int16)


def simulate_phone(pcm16k: np.ndarray) -> np.ndarray:
    """16 kHz wideband -> 8 kHz narrowband mu-law, offline."""
    return mulaw_roundtrip(resample(pcm16k, 16000, 8000))


def read_wav(path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as w:
        assert w.getsampwidth() == 2 and w.getnchannels() == 1, path
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16), w.getframerate()


def write_wav(path, pcm: np.ndarray, rate: int) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.astype(np.int16).tobytes())


def wav_bytes(pcm: np.ndarray, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.astype(np.int16).tobytes())
    return buf.getvalue()
