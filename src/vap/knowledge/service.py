"""Jobs: sync a knowledge source into documents + Qdrant; draft a profile from a site."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from loguru import logger
from sqlalchemy import select

from vap.config import get_settings
from vap.core.db import tenant_session
from vap.core.jobs import job
from vap.employees.profile import BusinessProfile
from vap.knowledge.chunk import chunk_text
from vap.knowledge.crawl import crawl
from vap.knowledge.index import KnowledgeIndex
from vap.knowledge.net import BlockedURL, SafeFetcher
from vap.knowledge.parse import ParsedPage
from vap.knowledge.profile_extract import extract_profile
from vap.llm import LLMNotConfigured, get_llm
from vap.models import KnowledgeDocument, KnowledgeSource, ProfileDraft

# Tests swap these for a fake site and a lexical embedder.
fetcher_factory: Callable[[], SafeFetcher] = SafeFetcher
index_factory: Callable[[], KnowledgeIndex] = KnowledgeIndex


def _uuid(v: str | uuid.UUID) -> uuid.UUID:
    return v if isinstance(v, uuid.UUID) else uuid.UUID(v)


async def _set(ws: uuid.UUID, model, row_id: uuid.UUID, **fields) -> None:
    async with tenant_session(workspace_id=ws) as s:
        row = await s.get(model, row_id)
        if row:
            for k, v in fields.items():
                setattr(row, k, v)


async def _pages(ws: uuid.UUID, src: KnowledgeSource) -> tuple[list[ParsedPage], dict[str, str]]:
    if src.kind == "website":
        s = get_settings()
        fetcher = fetcher_factory()
        try:
            res = await crawl(
                src.url or "", fetcher, max_pages=s.crawl_max_pages, max_depth=s.crawl_max_depth
            )
        finally:
            await fetcher.aclose()
        if not res.pages:
            raise BlockedURL("No readable pages were found on that site")
        return res.pages, res.skipped
    title = src.name
    return [
        ParsedPage(url=src.url or f"{src.kind}:{src.name}", title=title, text=src.body or "")
    ], {}


@job
async def sync_source(*, workspace_id: str, source_id: str, draft_id: str | None = None) -> None:
    ws, sid = _uuid(workspace_id), _uuid(source_id)
    async with tenant_session(workspace_id=ws) as s:
        src = await s.get(KnowledgeSource, sid)
        if src is None:
            return
        src.status, src.error = "syncing", None
        s.expunge(src)
    index = index_factory()
    try:
        pages, skipped = await _pages(ws, src)
        chunks_total = 0
        keep: set[str] = set()
        for page in pages:
            keep.add(page.url)
            async with tenant_session(workspace_id=ws) as s:
                doc = (
                    await s.execute(
                        select(KnowledgeDocument).where(
                            KnowledgeDocument.source_id == sid, KnowledgeDocument.url == page.url
                        )
                    )
                ).scalar_one_or_none()
                if doc and doc.content_hash == page.content_hash and doc.chunks:
                    chunks_total += doc.chunks
                    continue
                if doc is None:
                    doc = KnowledgeDocument(workspace_id=ws, source_id=sid, url=page.url)
                    s.add(doc)
                doc.title, doc.text, doc.content_hash = (
                    page.title[:500],
                    page.text,
                    page.content_hash,
                )
                await s.flush()
                doc_id = doc.id
            chunks = chunk_text(page.text, page.title)
            n = await index.upsert_document(
                ws, sid, doc_id, page.url, page.title, [(c.heading, c.text) for c in chunks]
            )
            await _set(ws, KnowledgeDocument, doc_id, chunks=n)
            chunks_total += n
        # Pages that disappeared from the site.
        async with tenant_session(workspace_id=ws) as s:
            stale = (
                (
                    await s.execute(
                        select(KnowledgeDocument).where(
                            KnowledgeDocument.source_id == sid, KnowledgeDocument.url.not_in(keep)
                        )
                    )
                )
                .scalars()
                .all()
            )
            for doc in stale:
                await index.delete(ws, document_id=str(doc.id))
                await s.delete(doc)
        await _set(
            ws,
            KnowledgeSource,
            sid,
            status="ready",
            error=None,
            last_synced_at=datetime.now(UTC),
            stats={"documents": len(pages), "chunks": chunks_total, "skipped": len(skipped)},
        )
        logger.info(f"Source {sid}: {len(pages)} documents, {chunks_total} chunks")
    except Exception as e:
        msg = str(e) if isinstance(e, BlockedURL) else f"Sync failed ({e.__class__.__name__})"
        if not isinstance(e, BlockedURL):
            logger.exception(f"Source {sid} failed")
        await _set(ws, KnowledgeSource, sid, status="failed", error=msg[:500])
        if draft_id:
            await _set(ws, ProfileDraft, _uuid(draft_id), status="failed", error=msg[:500])
        return
    if draft_id:
        await extract_profile_draft(workspace_id=str(ws), draft_id=draft_id)


@job
async def extract_profile_draft(*, workspace_id: str, draft_id: str) -> None:
    ws, did = _uuid(workspace_id), _uuid(draft_id)
    async with tenant_session(workspace_id=ws) as s:
        draft = await s.get(ProfileDraft, did)
        if draft is None or draft.source_id is None:
            return
        src = await s.get(KnowledgeSource, draft.source_id)
        docs = (
            (
                await s.execute(
                    select(KnowledgeDocument)
                    .where(KnowledgeDocument.source_id == draft.source_id)
                    .order_by(KnowledgeDocument.created_at)
                )
            )
            .scalars()
            .all()
        )
        pages = [ParsedPage(url=d.url, title=d.title, text=d.text) for d in docs]
        website = (src.url if src else "") or ""
    try:
        profile, citations, _name = await extract_profile(get_llm(), pages, website)
    except LLMNotConfigured as e:
        await _set(ws, ProfileDraft, did, status="failed", error=f"Can't draft a profile: {e}.")
        return
    except Exception as e:
        logger.exception(f"Profile draft {did} failed")
        await _set(
            ws,
            ProfileDraft,
            did,
            status="failed",
            error=f"Extraction failed ({e.__class__.__name__})",
        )
        return
    await _set(
        ws,
        ProfileDraft,
        did,
        status="ready",
        error=None,
        profile=BusinessProfile.model_validate(profile).model_dump(mode="json"),
        citations=citations,
    )
