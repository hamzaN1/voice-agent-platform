"""Knowledge sources, search, and website-based profile drafts."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from vap.api.audit import audit
from vap.api.deps import WS, WorkspaceContext, require_role
from vap.api.security import rate_limit
from vap.config import get_settings
from vap.core.jobs import enqueue
from vap.employees.profile import BusinessProfile
from vap.knowledge import service
from vap.knowledge.net import BlockedURL, normalize_url
from vap.knowledge.parse import SUPPORTED_FILES, parse_file
from vap.knowledge.profile_extract import SECTIONS, merge_sections
from vap.models import BusinessProfileRow, KnowledgeDocument, KnowledgeSource, ProfileDraft, Role

router = APIRouter(tags=["knowledge"])
MAX_UPLOAD = 5_000_000
MAX_TEXT = 200_000


class SourceIn(BaseModel):
    kind: Literal["website", "text"]
    name: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=2000)
    text: str | None = Field(default=None, max_length=MAX_TEXT)
    draft_profile: bool = Field(
        default=False, description="Websites: also draft a business profile"
    )


class SourceOut(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    url: str | None
    status: str
    error: str | None
    stats: dict[str, Any]
    last_synced_at: datetime | None
    created_at: datetime


class DocumentOut(BaseModel):
    id: uuid.UUID
    url: str
    title: str
    chunks: int
    chars: int


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    k: int = Field(default=5, ge=1, le=20)


class HitOut(BaseModel):
    score: float
    title: str
    url: str
    text: str
    source_id: str


class DraftOut(BaseModel):
    id: uuid.UUID
    source_id: uuid.UUID | None
    status: str
    error: str | None
    profile: BusinessProfile
    citations: dict[str, list[str]]
    created_at: datetime


class ApplyIn(BaseModel):
    sections: list[Literal["about", "contact", "hours", "services", "policies", "faqs"]] = Field(
        min_length=1
    )


def _source_out(s: KnowledgeSource) -> SourceOut:
    return SourceOut.model_validate(s, from_attributes=True)


async def _get_source(ctx: WorkspaceContext, source_id: uuid.UUID) -> KnowledgeSource:
    src = await ctx.db.get(KnowledgeSource, source_id)
    if src is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    return src


async def _start_sync(
    ctx: WorkspaceContext, src: KnowledgeSource, draft: ProfileDraft | None = None
) -> None:
    if src.kind == "website":
        await rate_limit(f"crawl:{ctx.workspace_id}", get_settings().crawl_limit_per_hour, 3600)
    src.status, src.error = "pending", None
    await ctx.db.flush()
    await ctx.commit()  # the job runs in its own transaction
    await enqueue(
        "sync_source",
        workspace_id=str(ctx.workspace_id),
        source_id=str(src.id),
        draft_id=str(draft.id) if draft else None,
    )
    await ctx.db.refresh(src)
    if draft:
        await ctx.db.refresh(draft)


# ---- sources -----------------------------------------------------------------------
@router.get("/w/{slug}/knowledge/sources", response_model=list[SourceOut])
async def list_sources(ctx: WS) -> list[SourceOut]:
    rows = await ctx.db.execute(select(KnowledgeSource).order_by(KnowledgeSource.created_at.desc()))
    return [_source_out(s) for s in rows.scalars()]


@router.post("/w/{slug}/knowledge/sources", response_model=SourceOut, status_code=201)
async def create_source(
    body: SourceIn, ctx: WorkspaceContext = require_role(Role.editor)
) -> SourceOut:
    draft = None
    if body.kind == "website":
        try:
            url = normalize_url(body.url or "")
            await service.fetcher_factory().check(url)
        except BlockedURL as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
        src = KnowledgeSource(
            workspace_id=ctx.workspace_id,
            kind="website",
            name=body.name or url.split("//", 1)[1].rstrip("/"),
            url=url,
            created_by=ctx.user.id,
        )
    else:
        if not (body.text or "").strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Add some text")
        src = KnowledgeSource(
            workspace_id=ctx.workspace_id,
            kind="text",
            name=body.name or "Notes",
            body=body.text,
            created_by=ctx.user.id,
        )
    ctx.db.add(src)
    await ctx.db.flush()
    if body.kind == "website" and body.draft_profile:
        draft = ProfileDraft(workspace_id=ctx.workspace_id, source_id=src.id)
        ctx.db.add(draft)
    audit(ctx, "knowledge.source_added", "knowledge_source", src.id, kind=src.kind, name=src.name)
    await _start_sync(ctx, src, draft)
    return _source_out(src)


@router.post("/w/{slug}/knowledge/files", response_model=SourceOut, status_code=201)
async def upload_file(
    file: UploadFile = File(...), ctx: WorkspaceContext = require_role(Role.editor)
) -> SourceOut:
    name = (file.filename or "upload").rsplit("/", 1)[-1][:200]
    if not name.lower().endswith(SUPPORTED_FILES):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"Supported files: {', '.join(SUPPORTED_FILES)}"
        )
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Files can be up to 5 MB")
    try:
        page = parse_file(data, name, file.content_type or "")
    except Exception:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Couldn't read that file"
        ) from None
    if len(page.text.strip()) < 20:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "No text found in that file")
    src = KnowledgeSource(
        workspace_id=ctx.workspace_id,
        kind="file",
        name=name,
        url=name,
        body=page.text,
        created_by=ctx.user.id,
    )
    ctx.db.add(src)
    await ctx.db.flush()
    audit(ctx, "knowledge.source_added", "knowledge_source", src.id, kind="file", name=name)
    await _start_sync(ctx, src)
    return _source_out(src)


@router.post("/w/{slug}/knowledge/sources/{source_id}/sync", response_model=SourceOut)
async def resync(
    source_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.editor)
) -> SourceOut:
    src = await _get_source(ctx, source_id)
    if src.status in ("pending", "syncing"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Already syncing")
    await _start_sync(ctx, src)
    return _source_out(src)


@router.delete("/w/{slug}/knowledge/sources/{source_id}", status_code=204)
async def delete_source(
    source_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.editor)
) -> None:
    src = await _get_source(ctx, source_id)
    await service.index_factory().delete(ctx.workspace_id, source_id=str(src.id))
    audit(ctx, "knowledge.source_deleted", "knowledge_source", src.id, name=src.name)
    await ctx.db.delete(src)


@router.get("/w/{slug}/knowledge/sources/{source_id}/documents", response_model=list[DocumentOut])
async def list_documents(source_id: uuid.UUID, ctx: WS) -> list[DocumentOut]:
    await _get_source(ctx, source_id)
    rows = await ctx.db.execute(
        select(
            KnowledgeDocument.id,
            KnowledgeDocument.url,
            KnowledgeDocument.title,
            KnowledgeDocument.chunks,
            func.length(KnowledgeDocument.text),
        )
        .where(KnowledgeDocument.source_id == source_id)
        .order_by(KnowledgeDocument.url)
    )
    return [DocumentOut(id=i, url=u, title=t, chunks=c, chars=n) for i, u, t, c, n in rows.all()]


@router.post("/w/{slug}/knowledge/search", response_model=list[HitOut])
async def search(body: SearchIn, ctx: WS) -> list[HitOut]:
    hits = await service.index_factory().search(ctx.workspace_id, body.query, k=body.k)
    return [
        HitOut(
            score=round(h.score, 4), title=h.title, url=h.url, text=h.text, source_id=h.source_id
        )
        for h in hits
    ]


# ---- profile drafts ----------------------------------------------------------------
def _draft_out(d: ProfileDraft) -> DraftOut:
    return DraftOut(
        id=d.id,
        source_id=d.source_id,
        status=d.status,
        error=d.error,
        profile=BusinessProfile.model_validate(d.profile or {}),
        citations=d.citations or {},
        created_at=d.created_at,
    )


@router.get("/w/{slug}/profile/draft", response_model=DraftOut | None)
async def latest_draft(ctx: WS) -> DraftOut | None:
    d = (
        await ctx.db.execute(
            select(ProfileDraft)
            .where(ProfileDraft.status.in_(["pending", "ready", "failed"]))
            .order_by(ProfileDraft.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return _draft_out(d) if d else None


class DraftIn(BaseModel):
    source_id: uuid.UUID


@router.post("/w/{slug}/profile/drafts", response_model=DraftOut, status_code=201)
async def new_draft(body: DraftIn, ctx: WorkspaceContext = require_role(Role.editor)) -> DraftOut:
    src = await _get_source(ctx, body.source_id)
    if src.kind != "website" or src.status != "ready":
        raise HTTPException(status.HTTP_409_CONFLICT, "Drafts come from a synced website")
    await _dismiss_open(ctx)
    d = ProfileDraft(workspace_id=ctx.workspace_id, source_id=src.id)
    ctx.db.add(d)
    await ctx.db.flush()
    await ctx.commit()
    await enqueue("extract_profile_draft", workspace_id=str(ctx.workspace_id), draft_id=str(d.id))
    await ctx.db.refresh(d)
    return _draft_out(d)


async def _dismiss_open(ctx: WorkspaceContext) -> None:
    rows = await ctx.db.execute(
        select(ProfileDraft).where(ProfileDraft.status.in_(["pending", "ready", "failed"]))
    )
    for d in rows.scalars():
        d.status = "dismissed"


async def _draft(ctx: WorkspaceContext, draft_id: uuid.UUID) -> ProfileDraft:
    d = await ctx.db.get(ProfileDraft, draft_id)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    return d


@router.post("/w/{slug}/profile/drafts/{draft_id}/apply", response_model=DraftOut)
async def apply_draft(
    draft_id: uuid.UUID, body: ApplyIn, ctx: WorkspaceContext = require_role(Role.editor)
) -> DraftOut:
    d = await _draft(ctx, draft_id)
    if d.status != "ready":
        raise HTTPException(status.HTTP_409_CONFLICT, "This draft can't be applied")
    row = await ctx.db.get(BusinessProfileRow, ctx.workspace_id)
    current = BusinessProfile.model_validate(row.profile if row else {})
    merged = merge_sections(current, BusinessProfile.model_validate(d.profile), list(body.sections))
    data = merged.model_dump(mode="json")
    sources = dict(row.sources) if row else {}
    for sec in body.sections:
        sources[sec] = d.citations.get(sec, [])
    await ctx.db.execute(
        pg_insert(BusinessProfileRow)
        .values(workspace_id=ctx.workspace_id, profile=data, sources=sources)
        .on_conflict_do_update(
            index_elements=["workspace_id"],
            set_={"profile": data, "sources": sources, "updated_at": func.now()},
        )
    )
    d.status = "applied"
    audit(ctx, "profile.draft_applied", "profile_draft", d.id, sections=list(body.sections))
    await ctx.db.flush()
    return _draft_out(d)


@router.post("/w/{slug}/profile/drafts/{draft_id}/dismiss", response_model=DraftOut)
async def dismiss_draft(
    draft_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.editor)
) -> DraftOut:
    d = await _draft(ctx, draft_id)
    d.status = "dismissed"
    await ctx.db.flush()
    return _draft_out(d)


__all__ = ["SECTIONS", "router"]
