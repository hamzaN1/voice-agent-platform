"""8 kHz STT benchmark: how much does telephony audio hurt each STT model?

Steps (each writes under bench/stt/; audio is not committed):

  prepare    Build the clip set: LibriSpeech dev-clean sample (real read speech,
             CC BY 4.0, 73 utterances) + booking-call sentences synthesized with
             Piper TTS (3 voices). Saves 16 kHz wideband WAVs + references.
  telephony  Play every clip through the real phone path (Asterisk loopback
             SIP call, G.711 mu-law, AudioSocket) and record the 8 kHz result.
  run        Transcribe each condition with every provider whose key is set,
             compute WER, write results.json and a markdown table.

Conditions:
  wb16       original 16 kHz audio (upper bound)
  tel8       real 8 kHz telephony audio from Asterisk, sent at 8 kHz
  tel8up16   the same telephony audio upsampled to 16 kHz before sending

    python scripts/stt_bench.py prepare
    python scripts/stt_bench.py telephony      # needs asterisk + agent running
    python scripts/stt_bench.py run [--providers deepgram-nova-3,whisper-small]
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

from vap.bench.audio import read_wav, resample, simulate_phone, write_wav
from vap.bench.domain_sentences import SENTENCES
from vap.bench.stt_providers import PROVIDERS, available_providers
from vap.bench.wer import wer
from vap.config import get_settings

ROOT = Path("bench/stt")
CLIPS = ROOT / "clips"
REFS = ROOT / "refs.jsonl"
LIBRI_URL = (
    "https://huggingface.co/api/datasets/hf-internal-testing/librispeech_asr_dummy/"
    "parquet/clean/validation/0.parquet"
)
PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en"
PIPER_VOICES = [
    "en_US/lessac/medium/en_US-lessac-medium",
    "en_US/ryan/medium/en_US-ryan-medium",
    "en_GB/alba/medium/en_GB-alba-medium",
]
CONDITIONS = ["wb16", "tel8", "tel8up16"]


def _download(url: str, dest: Path) -> Path:
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"  downloading {url.rsplit('/', 1)[-1]}")
        urllib.request.urlretrieve(url, dest)
    return dest


def prepare() -> None:
    import pyarrow.parquet as pq
    import soundfile as sf

    CLIPS.mkdir(parents=True, exist_ok=True)
    refs = []
    # 1. LibriSpeech sample
    pfile = _download(LIBRI_URL, ROOT / "cache" / "librispeech_dummy.parquet")
    table = pq.read_table(pfile).to_pylist()
    for row in table:
        audio, sr = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="int16")
        cid = f"libri-{row['id']}"
        write_wav(CLIPS / f"{cid}.wb16.wav", resample(audio, sr, 16000), 16000)
        refs.append({"id": cid, "set": "librispeech", "text": row["text"]})
    print(f"LibriSpeech: {len(table)} clips")

    # 2. Booking-call sentences, Piper TTS
    from piper import PiperVoice

    n = 0
    for v in PIPER_VOICES:
        name = v.rsplit("/", 1)[-1]
        model = _download(f"{PIPER_BASE}/{v}.onnx", ROOT / "cache" / f"{name}.onnx")
        _download(f"{PIPER_BASE}/{v}.onnx.json", ROOT / "cache" / f"{name}.onnx.json")
        voice = PiperVoice.load(str(model))
        for i, text in enumerate(SENTENCES):
            chunks = list(voice.synthesize(text))
            pcm = np.concatenate([c.audio_int16_array for c in chunks])
            sr = chunks[0].sample_rate
            cid = f"domain-{name}-{i:02d}"
            write_wav(CLIPS / f"{cid}.wb16.wav", resample(pcm, sr, 16000), 16000)
            refs.append({"id": cid, "set": "booking", "voice": name, "text": text})
            n += 1
    print(f"Booking sentences: {n} clips ({len(PIPER_VOICES)} voices)")
    REFS.write_text("\n".join(json.dumps(r) for r in refs) + "\n")


def load_refs() -> list[dict]:
    return [json.loads(x) for x in REFS.read_text().splitlines() if x.strip()]


async def _through_asterisk(server, pcm8: np.ndarray) -> np.ndarray:
    """Send one clip over a real loopback call to the echo extension; return what came back."""
    call = await server.place_call("7001")
    received = bytearray()

    async def collect():
        while True:
            f = await call.inbound.get()
            if f is None:
                break
            received.extend(f)

    task = asyncio.create_task(collect())
    await call.send_silence(1.0)
    await call.send_pcm(pcm8.tobytes())
    await call.send_silence(1.0)
    await call.hangup()
    await asyncio.wait_for(task, 5)
    rx = np.frombuffer(bytes(received), dtype=np.int16)
    # Locate the clip in the returned stream by cross-correlating with a
    # simulated copy, then cut exactly its length.
    ref = pcm8.astype(np.float32)
    corr = np.correlate(rx.astype(np.float32), ref, mode="valid")
    lag = int(np.argmax(corr))
    return rx[lag : lag + len(pcm8)]


async def telephony(concurrency: int = 6) -> None:
    from vap.telephony.loopback import SimCallServer

    refs = load_refs()
    todo = [r for r in refs if not (CLIPS / f"{r['id']}.tel8.wav").exists()]
    print(f"Routing {len(todo)} clips through Asterisk ({concurrency} calls at a time)")
    sem = asyncio.Semaphore(concurrency)
    sims = []

    async with SimCallServer(get_settings()) as server:

        async def one(r):
            async with sem:
                wb, _ = read_wav(CLIPS / f"{r['id']}.wb16.wav")
                pcm8 = resample(wb, 16000, 8000)
                out = await _through_asterisk(server, pcm8)
                write_wav(CLIPS / f"{r['id']}.tel8.wav", out, 8000)
                sim = simulate_phone(wb).astype(float)
                o = out.astype(float)
                sims.append(np.dot(o, sim) / (np.linalg.norm(o) * np.linalg.norm(sim) + 1e-9))

        t0 = time.time()
        await asyncio.gather(*(one(r) for r in todo))
    if sims:
        print(
            f"Done in {time.time() - t0:.0f}s. Similarity to offline G.711 simulation: "
            f"mean {np.mean(sims):.4f}, min {np.min(sims):.4f}"
        )


def _condition_audio(cid: str, cond: str) -> tuple[np.ndarray, int]:
    if cond == "wb16":
        return read_wav(CLIPS / f"{cid}.wb16.wav")
    pcm, sr = read_wav(CLIPS / f"{cid}.tel8.wav")
    if cond == "tel8up16":
        return resample(pcm, 8000, 16000), 16000
    return pcm, sr


def run(names: list[str] | None, conditions: list[str]) -> None:
    refs = load_refs()
    results_path = ROOT / "results.json"
    hyps_path = ROOT / "hypotheses.jsonl"
    cache: dict[tuple, str] = {}
    if hyps_path.exists():
        for line in hyps_path.read_text().splitlines():
            h = json.loads(line)
            cache[(h["provider"], h["condition"], h["id"])] = h["text"]
    providers = available_providers(names)
    if not providers:
        print("No providers available (check API keys in .env)")
        sys.exit(1)
    with hyps_path.open("a") as hf:
        for p in providers:
            for cond in conditions:
                if cond == "tel8" and not p.accepts_8k:
                    continue
                t0 = time.time()
                for r in refs:
                    key = (p.name, cond, r["id"])
                    if key in cache:
                        continue
                    pcm, sr = _condition_audio(r["id"], cond)
                    try:
                        text = p.transcribe(pcm, sr)
                    except Exception as e:  # keep going; record the failure
                        print(f"  {p.name} {cond} {r['id']}: {e.__class__.__name__}: {e}")
                        continue
                    cache[key] = text
                    row = {"provider": p.name, "condition": cond, "id": r["id"], "text": text}
                    hf.write(json.dumps(row) + "\n")
                    hf.flush()
                print(f"{p.name:28s} {cond:9s} {time.time() - t0:6.1f}s")
    # Score everything in the cache.
    results = []
    for pname, cond in sorted({(k[0], k[1]) for k in cache}):
        for subset in ("librispeech", "booking", "all"):
            rs = [r for r in refs if subset == "all" or r["set"] == subset]
            rs = [r for r in rs if (pname, cond, r["id"]) in cache]
            if not rs:
                continue
            res = wer([r["text"] for r in rs], [cache[(pname, cond, r["id"])] for r in rs])
            results.append({"provider": pname, "condition": cond, "set": subset, **res})
    results_path.write_text(json.dumps(results, indent=2))
    print(markdown_table(results))


def markdown_table(results: list[dict]) -> str:
    by = {(r["provider"], r["condition"], r["set"]): r for r in results}
    names = sorted({r["provider"] for r in results})
    lines = [
        "| Provider / model | Set | 16 kHz WER | 8 kHz phone WER | 8 kHz upsampled to 16k | "
        "Degradation (8k vs 16k) |",
        "|---|---|---|---|---|---|",
    ]
    for n in names:
        for s in ("booking", "librispeech", "all"):
            w = by.get((n, "wb16", s))
            t = by.get((n, "tel8", s))
            u = by.get((n, "tel8up16", s))
            if not (w or t or u):
                continue

            def f(x):
                return f"{x['wer'] * 100:.1f}%" if x else "n/a"

            best8 = min([x["wer"] for x in (t, u) if x], default=None)
            deg = f"{(best8 - w['wer']) * 100:+.1f} pts" if (w and best8 is not None) else "n/a"
            lines.append(f"| {n} | {s} | {f(w)} | {f(t)} | {f(u)} | {deg} |")
    words = {r["set"]: (r["utterances"], r["words"]) for r in results}
    lines.append("")
    lines.append(
        "Clips/words: "
        + ", ".join(f"{k} {v[0]} utterances / {v[1]} words" for k, v in sorted(words.items()))
    )
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prepare")
    t = sub.add_parser("telephony")
    t.add_argument("--concurrency", type=int, default=6)
    r = sub.add_parser("run")
    r.add_argument("--providers", default="", help=f"comma list of: {', '.join(PROVIDERS)}")
    r.add_argument("--conditions", default=",".join(CONDITIONS))
    sub.add_parser("table")
    a = ap.parse_args()
    if a.cmd == "prepare":
        prepare()
    elif a.cmd == "telephony":
        asyncio.run(telephony(a.concurrency))
    elif a.cmd == "run":
        names = [x for x in a.providers.split(",") if x] or None
        run(names, a.conditions.split(","))
    elif a.cmd == "table":
        print(markdown_table(json.loads((ROOT / "results.json").read_text())))


if __name__ == "__main__":
    main()
