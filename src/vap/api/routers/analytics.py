"""Post-call analysis, QA rubric, recordings, webhooks, dashboard and usage."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, get_args

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from vap.analytics import dashboard as dash
from vap.analytics.analysis import DEFAULT_RUBRIC, Criterion, rubric_for
from vap.api.audit import audit
from vap.api.deps import WS, WorkspaceContext, require_role
from vap.api.routers.conversations import _conversation
from vap.config import get_settings
from vap.core.crypto import encrypt
from vap.core.jobs import enqueue
from vap.knowledge.net import BlockedURL, normalize_url
from vap.models import (
    ConversationAnalysis,
    Role,
    SimScenario,
    SimSuite,
    TranscriptSegment,
    Webhook,
    WebhookDelivery,
)
from vap.sims.scenario import CallerFacts, Expect, Outcome, Scenario
from vap.webhooks import envelope, new_secret

router = APIRouter(tags=["analytics"])


# -- analysis ------------------------------------------------------------------------
class AnalysisOut(BaseModel):
    status: str
    error: str | None
    model: str | None
    summary: str | None
    crm_note: str | None
    intent: str | None
    sentiment: str | None
    outcome: str | None
    labels: list[str]
    scorecard: list[dict[str, Any]]
    qa_score: float | None
    promises: list[dict[str, Any]]
    unbacked_promises: int
    created_at: datetime


def analysis_out(a: ConversationAnalysis | None) -> AnalysisOut | None:
    if not a:
        return None
    return AnalysisOut(
        status=a.status,
        error=a.error,
        model=a.model,
        summary=a.summary,
        crm_note=a.crm_note,
        intent=a.intent,
        sentiment=a.sentiment,
        outcome=a.outcome,
        labels=a.labels or [],
        scorecard=a.scorecard or [],
        qa_score=a.qa_score,
        promises=a.promises or [],
        unbacked_promises=a.unbacked_promises,
        created_at=a.created_at,
    )


@router.get("/w/{slug}/conversations/{conversation_id}/analysis", response_model=AnalysisOut | None)
async def get_analysis(conversation_id: uuid.UUID, ctx: WS) -> AnalysisOut | None:
    conv = await _conversation(ctx, conversation_id)
    return analysis_out(await ctx.db.get(ConversationAnalysis, conv.id))


@router.post("/w/{slug}/conversations/{conversation_id}/analysis", status_code=202)
async def rerun_analysis(
    conversation_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.editor)
) -> dict:
    conv = await _conversation(ctx, conversation_id)
    if conv.ended_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The conversation hasn't ended")
    await ctx.commit()
    # Re-analysis doesn't re-send conversation.completed.
    await enqueue(
        "analyze_conversation",
        workspace_id=str(ctx.workspace_id),
        conversation_id=str(conv.id),
        notify=False,
    )
    return {"queued": True}


# -- QA rubric -----------------------------------------------------------------------
class RubricIn(BaseModel):
    criteria: list[Criterion] = Field(min_length=1, max_length=15)


class RubricOut(BaseModel):
    criteria: list[Criterion]
    is_default: bool


@router.get("/w/{slug}/qa-rubric", response_model=RubricOut)
async def get_rubric(ctx: WS) -> RubricOut:
    settings = ctx.workspace.settings or {}
    return RubricOut(criteria=rubric_for(settings), is_default=not settings.get("qa_rubric"))


@router.put("/w/{slug}/qa-rubric", response_model=RubricOut)
async def put_rubric(body: RubricIn, ctx: WorkspaceContext = require_role(Role.admin)) -> RubricOut:
    ids = [c.id for c in body.criteria]
    if len(set(ids)) != len(ids):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Criterion ids must be unique")
    ws = ctx.workspace
    ws.settings = {**(ws.settings or {}), "qa_rubric": [c.model_dump() for c in body.criteria]}
    flag_modified(ws, "settings")
    audit(ctx, "qa_rubric.updated", "workspace", ws.id, criteria=len(ids))
    await ctx.db.flush()
    return RubricOut(criteria=body.criteria, is_default=False)


@router.delete("/w/{slug}/qa-rubric", response_model=RubricOut)
async def reset_rubric(ctx: WorkspaceContext = require_role(Role.admin)) -> RubricOut:
    ws = ctx.workspace
    ws.settings = {k: v for k, v in (ws.settings or {}).items() if k != "qa_rubric"}
    flag_modified(ws, "settings")
    await ctx.db.flush()
    return RubricOut(criteria=[Criterion(**c) for c in DEFAULT_RUBRIC], is_default=True)


# -- recordings --------------------------------------------------------------------------
class RecordingSettings(BaseModel):
    enabled: bool = False
    announce: bool = Field(
        default=True, description="Tell callers the call is recorded before the greeting"
    )


@router.get("/w/{slug}/recording-settings", response_model=RecordingSettings)
async def get_recording_settings(ctx: WS) -> RecordingSettings:
    return RecordingSettings.model_validate((ctx.workspace.settings or {}).get("recording") or {})


@router.put("/w/{slug}/recording-settings", response_model=RecordingSettings)
async def put_recording_settings(
    body: RecordingSettings, ctx: WorkspaceContext = require_role(Role.admin)
) -> RecordingSettings:
    ws = ctx.workspace
    ws.settings = {**(ws.settings or {}), "recording": body.model_dump()}
    flag_modified(ws, "settings")
    audit(ctx, "recording.settings_changed", "workspace", ws.id, **body.model_dump())
    await ctx.db.flush()
    return body


@router.get("/w/{slug}/conversations/{conversation_id}/recording")
async def get_recording(conversation_id: uuid.UUID, ctx: WS) -> FileResponse:
    conv = await _conversation(ctx, conversation_id)
    if not conv.recording_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No recording")
    root = get_settings().recordings_dir.resolve()
    path = (root / conv.recording_path).resolve()
    # Stored paths are ours, but never serve outside the recordings dir or another tenant's.
    if not path.is_relative_to(root / str(ctx.workspace_id)) or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No recording")
    return FileResponse(path, media_type="audio/wav", filename=f"{conv.id}.wav")


# -- conversation -> scenario --------------------------------------------------------------
class ToScenarioIn(BaseModel):
    suite_id: uuid.UUID
    name: str | None = Field(default=None, max_length=200)


@router.post("/w/{slug}/conversations/{conversation_id}/scenario", status_code=201)
async def conversation_to_scenario(
    conversation_id: uuid.UUID,
    body: ToScenarioIn,
    ctx: WorkspaceContext = require_role(Role.editor),
) -> Scenario:
    """Replay what a real caller said as a scripted simulation (regression test)."""
    conv = await _conversation(ctx, conversation_id)
    suite = await ctx.db.get(SimSuite, body.suite_id)
    if not suite or suite.workspace_id != ctx.workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Suite not found")
    lines = [
        s.text
        for s in (
            await ctx.db.execute(
                select(TranscriptSegment)
                .where(
                    TranscriptSegment.conversation_id == conv.id, TranscriptSegment.role == "user"
                )
                .order_by(TranscriptSegment.at)
            )
        ).scalars()
    ]
    if not lines:
        raise HTTPException(status.HTTP_409_CONFLICT, "The caller didn't say anything")
    a = await ctx.db.get(ConversationAnalysis, conv.id)
    outcome = conv.outcome if conv.outcome in get_args(Outcome) else None
    sc = Scenario(
        name=body.name
        or (a.intent.replace("_", " ").capitalize() if a and a.intent else "Real call"),
        persona="A real caller (replayed from a conversation).",
        goal=(a.summary if a and a.summary else "Same as the original call")[:1000],
        facts=CallerFacts(phone=conv.from_number or "555-0142"),
        script=lines[:30],
        expect=Expect(outcome=outcome, max_turns=max(len(lines) + 2, 4)),
    )
    count = len(
        (await ctx.db.execute(select(SimScenario.id).where(SimScenario.suite_id == suite.id))).all()
    )
    ctx.db.add(
        SimScenario(
            workspace_id=ctx.workspace_id,
            suite_id=suite.id,
            position=count,
            spec=sc.model_dump(mode="json"),
        )
    )
    audit(ctx, "simulation.scenario_from_call", "sim_suite", suite.id, conversation=str(conv.id))
    await ctx.db.flush()
    return sc


# -- webhooks -------------------------------------------------------------------------------
EventName = Literal["conversation.completed", "appointment.created", "message.created"]


class WebhookIn(BaseModel):
    url: str = Field(max_length=2000)
    description: str | None = Field(default=None, max_length=200)
    events: list[EventName] = Field(min_length=1)
    active: bool = True


class WebhookPatch(BaseModel):
    url: str | None = Field(default=None, max_length=2000)
    description: str | None = Field(default=None, max_length=200)
    events: list[EventName] | None = Field(default=None, min_length=1)
    active: bool | None = None


class WebhookOut(BaseModel):
    id: uuid.UUID
    url: str
    description: str | None
    events: list[str]
    active: bool
    created_at: datetime
    # Only returned when the endpoint is created or the secret rotated.
    secret: str | None = None


class DeliveryOut(BaseModel):
    id: uuid.UUID
    event: str
    event_id: str
    status: str
    attempts: int
    last_status_code: int | None
    last_error: str | None
    next_attempt_at: datetime | None
    delivered_at: datetime | None
    created_at: datetime


def _hook_out(h: Webhook, secret: str | None = None) -> WebhookOut:
    return WebhookOut(
        id=h.id,
        url=h.url,
        description=h.description,
        events=list(h.events),
        active=h.active,
        created_at=h.created_at,
        secret=secret,
    )


async def _checked_url(url: str) -> str:
    from vap import webhooks

    try:
        url = normalize_url(url)
        await webhooks.fetcher_factory().check(url)
    except BlockedURL as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    if not url.startswith("https://") and not get_settings().allow_http_webhooks:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Webhook URLs must use https")
    return url


async def _hook(ctx: WorkspaceContext, hook_id: uuid.UUID) -> Webhook:
    h = await ctx.db.get(Webhook, hook_id)
    if not h or h.workspace_id != ctx.workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Webhook not found")
    return h


@router.get("/w/{slug}/webhooks", response_model=list[WebhookOut])
async def list_webhooks(ctx: WorkspaceContext = require_role(Role.admin)) -> list[WebhookOut]:
    rows = await ctx.db.execute(select(Webhook).order_by(Webhook.created_at))
    return [_hook_out(h) for h in rows.scalars()]


@router.post("/w/{slug}/webhooks", response_model=WebhookOut, status_code=201)
async def create_webhook(
    body: WebhookIn, ctx: WorkspaceContext = require_role(Role.admin)
) -> WebhookOut:
    secret = new_secret()
    h = Webhook(
        workspace_id=ctx.workspace_id,
        url=await _checked_url(body.url),
        description=body.description,
        events=sorted(set(body.events)),
        active=body.active,
        secret_enc=encrypt(secret),
    )
    ctx.db.add(h)
    await ctx.db.flush()
    audit(ctx, "webhook.created", "webhook", h.id, url=h.url, events=h.events)
    return _hook_out(h, secret)


@router.patch("/w/{slug}/webhooks/{hook_id}", response_model=WebhookOut)
async def update_webhook(
    hook_id: uuid.UUID, body: WebhookPatch, ctx: WorkspaceContext = require_role(Role.admin)
) -> WebhookOut:
    h = await _hook(ctx, hook_id)
    if body.url is not None:
        h.url = await _checked_url(body.url)
    if body.description is not None:
        h.description = body.description
    if body.events is not None:
        h.events = sorted(set(body.events))
    if body.active is not None:
        h.active = body.active
    audit(ctx, "webhook.updated", "webhook", h.id, **body.model_dump(exclude_unset=True))
    await ctx.db.flush()
    return _hook_out(h)


@router.post("/w/{slug}/webhooks/{hook_id}/rotate-secret", response_model=WebhookOut)
async def rotate_secret(
    hook_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.admin)
) -> WebhookOut:
    h = await _hook(ctx, hook_id)
    secret = new_secret()
    h.secret_enc = encrypt(secret)
    audit(ctx, "webhook.secret_rotated", "webhook", h.id)
    await ctx.db.flush()
    return _hook_out(h, secret)


@router.delete("/w/{slug}/webhooks/{hook_id}", status_code=204)
async def delete_webhook(
    hook_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.admin)
) -> None:
    h = await _hook(ctx, hook_id)
    audit(ctx, "webhook.deleted", "webhook", h.id, url=h.url)
    await ctx.db.delete(h)


@router.post("/w/{slug}/webhooks/{hook_id}/test", response_model=DeliveryOut)
async def test_webhook(
    hook_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.admin)
) -> DeliveryOut:
    """Send a sample event now, to this endpoint only."""
    h = await _hook(ctx, hook_id)
    event = h.events[0]
    env = envelope(
        ctx.workspace_id, event, {"test": True, "note": "Sample event from the dashboard"}
    )
    d = WebhookDelivery(
        workspace_id=ctx.workspace_id, webhook_id=h.id, event=event, event_id=env["id"], payload=env
    )
    ctx.db.add(d)
    await ctx.db.flush()
    await ctx.commit()
    from vap.webhooks import deliver_webhook

    await deliver_webhook(workspace_id=str(ctx.workspace_id), delivery_id=str(d.id))
    await ctx.db.refresh(d)
    return DeliveryOut.model_validate(d, from_attributes=True)


@router.get("/w/{slug}/webhooks/{hook_id}/deliveries", response_model=list[DeliveryOut])
async def list_deliveries(
    hook_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.admin)
) -> list[DeliveryOut]:
    h = await _hook(ctx, hook_id)
    rows = await ctx.db.execute(
        select(WebhookDelivery)
        .where(WebhookDelivery.webhook_id == h.id)
        .order_by(WebhookDelivery.created_at.desc())
        .limit(50)
    )
    return [DeliveryOut.model_validate(d, from_attributes=True) for d in rows.scalars()]


@router.post("/w/{slug}/webhook-deliveries/{delivery_id}/redeliver", response_model=DeliveryOut)
async def redeliver(
    delivery_id: uuid.UUID, ctx: WorkspaceContext = require_role(Role.admin)
) -> DeliveryOut:
    d = await ctx.db.get(WebhookDelivery, delivery_id)
    if not d or d.workspace_id != ctx.workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery not found")
    # Same event id: receivers can de-duplicate.
    d.status, d.attempts, d.next_attempt_at = "pending", 0, None
    await ctx.db.flush()
    await ctx.commit()
    await enqueue("deliver_webhook", workspace_id=str(ctx.workspace_id), delivery_id=str(d.id))
    await ctx.db.refresh(d)
    return DeliveryOut.model_validate(d, from_attributes=True)


# -- dashboard and usage ------------------------------------------------------------------
@router.get("/w/{slug}/dashboard")
async def get_dashboard(ctx: WS, days: int = 14, include_simulations: bool = False) -> dict:
    days = max(1, min(days, 90))
    return await dash.dashboard(
        ctx.db, ctx.workspace_id, ctx.workspace.timezone, days, include_simulations
    )


@router.get("/w/{slug}/usage")
async def get_usage(ctx: WS) -> dict:
    return await dash.usage(ctx.db, ctx.workspace_id, ctx.workspace.timezone)
