"""Embedders: local fastembed by default; a lexical hash embedder for tests."""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import math
import re
from functools import lru_cache
from typing import Protocol

from vap.config import Settings, get_settings

DIM = 384


class Embedder(Protocol):
    name: str
    dim: int

    async def documents(self, texts: list[str]) -> list[list[float]]: ...
    async def query(self, text: str) -> list[float]: ...


class FastEmbedder:
    """BAAI/bge-small-en-v1.5 on CPU via ONNX (about 15 ms per query)."""

    name = "bge-small-en-v1.5"
    dim = DIM

    def __init__(self, cache_dir: str):
        from fastembed import TextEmbedding

        self.model = TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=cache_dir)

    async def documents(self, texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(
            lambda: [v.tolist() for v in self.model.embed(texts, batch_size=32)]
        )

    async def query(self, text: str) -> list[float]:
        return await asyncio.to_thread(lambda: next(iter(self.model.query_embed([text]))).tolist())


_WORD = re.compile(r"[a-z0-9]+")


class HashEmbedder:
    """Bag of words (plus bigrams) hashed into DIM buckets. Lexical, deterministic, instant."""

    name = "hash"
    dim = DIM

    def _vec(self, text: str) -> list[float]:
        words = _WORD.findall(text.lower())
        feats = words + [f"{a}_{b}" for a, b in itertools.pairwise(words)]
        v = [0.0] * DIM
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            v[h % DIM] += 1.0 if (h >> 32) & 1 else -1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    async def documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    async def query(self, text: str) -> list[float]:
        return self._vec(text)


@lru_cache
def _cached(kind: str, cache_dir: str) -> Embedder:
    if kind == "hash":
        return HashEmbedder()
    if kind == "fastembed":
        return FastEmbedder(cache_dir)
    raise ValueError(f"Unknown embedder {kind!r}")


def get_embedder(settings: Settings | None = None) -> Embedder:
    s = settings or get_settings()
    s.models_dir.mkdir(parents=True, exist_ok=True)
    return _cached(s.embedder, str(s.models_dir))
