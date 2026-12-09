"""Retrieval quality on a labelled set: recall@1/3/5 and MRR, per embedder.

    python scripts/knowledge_eval.py            # bge-small (local) vs lexical hash

Indexes evals/knowledge/docs into a throwaway Qdrant workspace with the real
chunker and index code, runs every query, and checks where the labelled
document's first chunk ranks.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from pathlib import Path

from vap.config import get_settings
from vap.knowledge.chunk import chunk_text
from vap.knowledge.embed import HashEmbedder, get_embedder
from vap.knowledge.index import KnowledgeIndex

ROOT = Path(__file__).resolve().parents[1] / "evals" / "knowledge"


async def run(embedder) -> dict:
    index = KnowledgeIndex(embedder, collection="knowledge_eval")
    ws, src = uuid.uuid4(), uuid.uuid4()
    for path in sorted((ROOT / "docs").glob("*.md")):
        text = path.read_text()
        chunks = chunk_text(text, path.stem)
        pairs = [(c.heading, c.text) for c in chunks]
        doc_id = uuid.uuid5(src, path.name)
        await index.upsert_document(ws, src, doc_id, path.name, path.stem, pairs)
    queries = json.loads((ROOT / "queries.json").read_text())
    ranks, misses, latencies = [], [], []
    for q in queries:
        t = time.perf_counter()
        hits = await index.search(ws, q["q"], k=10)
        latencies.append((time.perf_counter() - t) * 1000)
        docs: list[str] = []
        for h in hits:
            if h.url not in docs:
                docs.append(h.url)
        rank = docs.index(q["doc"]) + 1 if q["doc"] in docs else None
        ranks.append(rank)
        if rank != 1:
            misses.append((q["q"], q["doc"], docs[:2]))
    await index.delete(ws)
    n = len(ranks)
    latencies.sort()
    return {
        "embedder": embedder.name,
        "queries": n,
        "recall@1": sum(r == 1 for r in ranks) / n,
        "recall@3": sum(r is not None and r <= 3 for r in ranks) / n,
        "recall@5": sum(r is not None and r <= 5 for r in ranks) / n,
        "mrr": sum(1 / r for r in ranks if r) / n,
        "search_ms_p50": latencies[n // 2],
        "misses": misses,
    }


async def main() -> None:
    settings = get_settings()
    settings.embedder = "fastembed"
    results = [await run(HashEmbedder()), await run(get_embedder(settings))]
    print("| Embedder | Recall@1 | Recall@3 | Recall@5 | MRR | Search p50 |")
    print("|---|---|---|---|---|---|")
    for r in results:
        print(
            f"| {r['embedder']} | {r['recall@1']:.2f} | {r['recall@3']:.2f} | {r['recall@5']:.2f} "
            f"| {r['mrr']:.2f} | {r['search_ms_p50']:.0f} ms |"
        )
    if "-v" in sys.argv:
        for r in results:
            print(f"\n{r['embedder']} misses at rank 1:")
            for q, want, got in r["misses"]:
                print(f"  {q!r}: want {want}, got {got}")


if __name__ == "__main__":
    asyncio.run(main())
