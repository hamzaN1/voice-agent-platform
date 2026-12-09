"""Job: analyze a conversation after it ends, then announce it (webhook)."""

from __future__ import annotations

import uuid

from loguru import logger
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from vap.analytics.analysis import analyze, rubric_for
from vap.core.db import tenant_session
from vap.core.jobs import job
from vap.llm import LLMNotConfigured, get_llm
from vap.models import (
    Conversation,
    ConversationAnalysis,
    ToolCall,
    TranscriptSegment,
    Workspace,
)
from vap.sims.promises import find_promises


async def _save(ws: uuid.UUID, conv_id: uuid.UUID, **fields) -> None:
    async with tenant_session(workspace_id=ws) as s:
        stmt = pg_insert(ConversationAnalysis).values(
            conversation_id=conv_id, workspace_id=ws, **fields
        )
        await s.execute(stmt.on_conflict_do_update(index_elements=["conversation_id"], set_=fields))


@job
async def analyze_conversation(
    workspace_id: str, conversation_id: str, notify: bool = True
) -> None:
    ws, cid = uuid.UUID(str(workspace_id)), uuid.UUID(str(conversation_id))
    async with tenant_session(workspace_id=ws) as s:
        conv = await s.get(Conversation, cid)
        if not conv:
            return
        workspace = await s.get(Workspace, ws)
        segs = list(
            (
                await s.execute(
                    select(TranscriptSegment)
                    .where(TranscriptSegment.conversation_id == cid)
                    .order_by(TranscriptSegment.at)
                )
            ).scalars()
        )
        tools = [
            {"name": t.name, "args": t.args, "result": t.result, "ok": t.ok}
            for t in (
                await s.execute(
                    select(ToolCall).where(ToolCall.conversation_id == cid).order_by(ToolCall.at)
                )
            ).scalars()
        ]
        business, settings = workspace.name, dict(workspace.settings or {})
        employee = (conv.meta or {}).get("employee_name", "the AI")
        channel = conv.channel

    lines = [(x.role, x.text) for x in segs]
    promises = find_promises([t for r, t in lines if r == "assistant"], tools)
    base = {
        "promises": [p.__dict__ for p in promises],
        "unbacked_promises": sum(1 for p in promises if not p.backed),
    }
    if not any(r == "user" for r, _ in lines):
        await _save(ws, cid, status="done", summary="The caller didn't say anything.", **base)
    else:
        try:
            out, card, qa = await analyze(
                get_llm(),
                business=business,
                employee=employee,
                lines=lines,
                tools=tools,
                rubric=rubric_for(settings),
            )
            await _save(
                ws,
                cid,
                status="done",
                error=None,
                model=getattr(get_llm(), "name", None),
                summary=out.summary,
                crm_note=out.crm_note,
                intent=out.intent[:80],
                sentiment=out.sentiment,
                outcome=out.outcome,
                labels=out.labels,
                scorecard=card,
                qa_score=qa,
                **base,
            )
        except LLMNotConfigured:
            await _save(
                ws,
                cid,
                status="partial",
                error="Summary and QA need ANTHROPIC_API_KEY; the promise check ran.",
                **base,
            )
        except Exception as e:
            logger.exception(f"Analysis of {cid} failed")
            await _save(ws, cid, status="failed", error=f"{type(e).__name__}: {e}"[:500], **base)

    # Simulated calls stay inside the product: no webhooks to the customer's systems.
    if notify and channel != "simulation":
        from vap.webhooks import safe_emit

        await safe_emit(ws, "conversation.completed", await completed_payload(ws, cid))


async def completed_payload(ws: uuid.UUID, cid: uuid.UUID) -> dict:
    async with tenant_session(workspace_id=ws) as s:
        conv = await s.get(Conversation, cid)
        a = await s.get(ConversationAnalysis, cid)
        segs = (
            await s.execute(
                select(TranscriptSegment)
                .where(TranscriptSegment.conversation_id == cid)
                .order_by(TranscriptSegment.at)
            )
        ).scalars()
        duration = (conv.ended_at - conv.started_at).total_seconds() if conv.ended_at else None
        return {
            "conversation": {
                "id": str(conv.id),
                "employee_id": str(conv.employee_id) if conv.employee_id else None,
                "employee_name": (conv.meta or {}).get("employee_name"),
                "channel": conv.channel,
                "from_number": conv.from_number,
                "started_at": conv.started_at.isoformat(),
                "ended_at": conv.ended_at.isoformat() if conv.ended_at else None,
                "duration_s": round(duration) if duration is not None else None,
                "outcome": conv.outcome,
                "end_reason": conv.end_reason,
            },
            "analysis": None
            if not a
            else {
                "status": a.status,
                "summary": a.summary,
                "crm_note": a.crm_note,
                "intent": a.intent,
                "sentiment": a.sentiment,
                "labels": a.labels,
                "qa_score": a.qa_score,
                "unbacked_promises": a.unbacked_promises,
            },
            "transcript": [{"role": x.role, "text": x.text} for x in segs],
        }
