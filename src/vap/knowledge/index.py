"""Qdrant index. Every read and write is scoped to one workspace by construction."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from functools import lru_cache

from qdrant_client import AsyncQdrantClient, models

from vap.config import get_settings
from vap.knowledge.embed import Embedder, get_embedder


@dataclass
class Hit:
    score: float
    text: str
    title: str
    url: str
    source_id: str
    document_id: str


@lru_cache
def _client(url: str) -> AsyncQdrantClient:
    return AsyncQdrantClient(url=url, timeout=10)


class KnowledgeIndex:
    def __init__(self, embedder: Embedder | None = None, collection: str | None = None):
        s = get_settings()
        self.embedder = embedder or get_embedder(s)
        # One collection per embedder (vector spaces are not interchangeable).
        self.collection = (
            f"{collection or s.qdrant_collection}_{self.embedder.name.replace('.', '_')}"
        )
        self.client = _client(s.qdrant_url)
        self._ready = False

    async def ensure(self) -> None:
        if self._ready:
            return
        if not await self.client.collection_exists(self.collection):
            await self.client.create_collection(
                self.collection,
                vectors_config=models.VectorParams(
                    size=self.embedder.dim, distance=models.Distance.COSINE
                ),
                # Multitenancy: index per workspace rather than one global HNSW graph.
                hnsw_config=models.HnswConfigDiff(payload_m=16, m=0),
            )
            await self.client.create_payload_index(
                self.collection,
                "workspace_id",
                models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=True),
            )
            await self.client.create_payload_index(
                self.collection, "source_id", models.PayloadSchemaType.KEYWORD
            )
            await self.client.create_payload_index(
                self.collection, "document_id", models.PayloadSchemaType.KEYWORD
            )
        self._ready = True

    @staticmethod
    def _scope(workspace_id: uuid.UUID | str, **eq: str | list[str] | None) -> models.Filter:
        must: list[models.Condition] = [
            models.FieldCondition(
                key="workspace_id", match=models.MatchValue(value=str(workspace_id))
            )
        ]
        for key, value in eq.items():
            if value is None or value == []:
                continue
            match = (
                models.MatchAny(any=[str(v) for v in value])
                if isinstance(value, list)
                else models.MatchValue(value=str(value))
            )
            must.append(models.FieldCondition(key=key, match=match))
        return models.Filter(must=must)

    async def upsert_document(
        self,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        document_id: uuid.UUID,
        url: str,
        title: str,
        chunks: list[tuple[str, str]],  # (heading, text)
    ) -> int:
        await self.ensure()
        await self.delete(workspace_id, document_id=str(document_id))
        if not chunks:
            return 0
        vectors = await self.embedder.documents([f"{title}\n{h}\n{t}" for h, t in chunks])
        points = [
            models.PointStruct(
                id=str(uuid.uuid5(document_id, str(i))),
                vector=v,
                payload={
                    "workspace_id": str(workspace_id),
                    "source_id": str(source_id),
                    "document_id": str(document_id),
                    "url": url,
                    "title": title,
                    "heading": h,
                    "text": t,
                    "idx": i,
                },
            )
            for i, ((h, t), v) in enumerate(zip(chunks, vectors, strict=True))
        ]
        await self.client.upsert(self.collection, points=points, wait=True)
        return len(points)

    async def delete(
        self,
        workspace_id: uuid.UUID | str,
        *,
        source_id: str | None = None,
        document_id: str | None = None,
    ) -> None:
        await self.ensure()
        await self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(
                filter=self._scope(workspace_id, source_id=source_id, document_id=document_id)
            ),
            wait=True,
        )

    async def search(
        self,
        workspace_id: uuid.UUID | str,
        query: str,
        *,
        k: int = 4,
        source_ids: list[str] | None = None,
        min_score: float = 0.0,
    ) -> list[Hit]:
        await self.ensure()
        vector = await self.embedder.query(query)
        res = await self.client.query_points(
            self.collection,
            query=vector,
            query_filter=self._scope(workspace_id, source_id=source_ids or None),
            limit=k,
            with_payload=True,
        )
        return [
            Hit(
                score=p.score,
                text=p.payload["text"],
                title=p.payload.get("title", ""),
                url=p.payload.get("url", ""),
                source_id=p.payload["source_id"],
                document_id=p.payload["document_id"],
            )
            for p in res.points
            if p.payload and p.score >= min_score
        ]

    async def count(self, workspace_id: uuid.UUID | str) -> int:
        await self.ensure()
        return (
            await self.client.count(
                self.collection, count_filter=self._scope(workspace_id), exact=True
            )
        ).count
