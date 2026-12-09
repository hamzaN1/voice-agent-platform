"""Conversations (calls), live events, and what employees produced."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from vap.api.deps import WS
from vap.core import events
from vap.models import Appointment, Conversation, Message, ToolCall, TranscriptSegment, Turn

router = APIRouter(tags=["conversations"])


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ConversationOut(ORM):
    id: uuid.UUID
    employee_id: uuid.UUID | None
    employee_version_id: uuid.UUID | None
    channel: str
    from_number: str | None
    to_number: str | None
    started_at: datetime
    ended_at: datetime | None
    end_reason: str | None
    outcome: str | None
    transfer_target: str | None
    recording_path: str | None
    meta: dict[str, Any]


class TurnOut(ORM):
    idx: int
    user_text: str | None
    bot_text: str | None
    interrupted: bool
    stt_ms: int | None
    llm_ttft_ms: int | None
    tts_ttfb_ms: int | None
    ttfa_ms: int | None


class SegmentOut(ORM):
    role: str
    text: str
    at: datetime


class ToolCallOut(ORM):
    name: str
    args: dict[str, Any]
    result: Any
    ok: bool
    ms: int
    at: datetime


class ConversationDetail(ConversationOut):
    turns: list[TurnOut]
    transcript: list[SegmentOut]
    tool_calls: list[ToolCallOut]


class AppointmentOut(ORM):
    id: uuid.UUID
    service: str
    name: str
    phone: str
    starts_at: datetime
    ends_at: datetime
    status: str
    confirmation_code: str
    conversation_id: uuid.UUID | None
    employee_id: uuid.UUID | None


class MessageOut(ORM):
    id: uuid.UUID
    kind: str
    name: str | None
    phone: str | None
    body: str
    data: dict[str, Any]
    urgent: bool
    status: str
    created_at: datetime
    conversation_id: uuid.UUID | None
    employee_id: uuid.UUID | None


@router.get("/w/{slug}/conversations", response_model=list[ConversationOut])
async def list_conversations(
    ctx: WS, employee_id: uuid.UUID | None = None, limit: int = 50
) -> list[Conversation]:
    q = select(Conversation).where(Conversation.workspace_id == ctx.workspace_id)
    if employee_id:
        q = q.where(Conversation.employee_id == employee_id)
    rows = await ctx.db.execute(q.order_by(Conversation.started_at.desc()).limit(min(limit, 200)))
    return list(rows.scalars())


async def _conversation(ctx, conversation_id: uuid.UUID) -> Conversation:
    conv = await ctx.db.get(Conversation, conversation_id)
    if not conv or conv.workspace_id != ctx.workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return conv


@router.get("/w/{slug}/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(conversation_id: uuid.UUID, ctx: WS) -> dict[str, Any]:
    conv = await _conversation(ctx, conversation_id)

    async def all_of(model, order):
        rows = await ctx.db.execute(
            select(model).where(model.conversation_id == conv.id).order_by(order)
        )
        return list(rows.scalars())

    return {
        **ConversationOut.model_validate(conv).model_dump(),
        "turns": await all_of(Turn, Turn.idx),
        "transcript": await all_of(TranscriptSegment, TranscriptSegment.at),
        "tool_calls": await all_of(ToolCall, ToolCall.at),
    }


@router.get("/w/{slug}/conversations/{conversation_id}/events")
async def conversation_events(conversation_id: uuid.UUID, ctx: WS, request: Request):
    """Server-sent events: transcript, turn latency and tool calls as they happen."""
    conv = await _conversation(ctx, conversation_id)
    ws_id = ctx.workspace_id
    # Release the DB connection: this response can stay open for minutes.
    await ctx.db.commit()
    await ctx.db.close()

    # A reconnecting EventSource sends the last id it saw: resume after it.
    last_id = request.headers.get("last-event-id") or "0"
    ended = conv.ended_at is not None

    async def stream():
        yield "retry: 2000\n\n"
        if ended:  # nothing more will happen: replay what is stored, then close
            past = await events.history(ws_id, conv.id, after=last_id)
            for entry_id, event in past:
                yield f"id: {entry_id}\ndata: {json.dumps(event)}\n\n"
            if not any(e.get("type") == "ended" for _, e in past):
                yield f"data: {json.dumps({'type': 'ended'})}\n\n"
            return
        async for entry_id, event in events.follow(ws_id, conv.id, last_id=last_id, block_ms=10000):
            if await request.is_disconnected():
                break
            if event is None:
                yield ": keepalive\n\n"
                continue
            yield f"id: {entry_id}\ndata: {json.dumps(event)}\n\n"
            if event.get("type") == "ended":
                break

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/w/{slug}/appointments", response_model=list[AppointmentOut])
async def list_appointments(ctx: WS, limit: int = 100) -> list[Appointment]:
    rows = await ctx.db.execute(
        select(Appointment)
        .where(Appointment.workspace_id == ctx.workspace_id)
        .order_by(Appointment.starts_at.desc())
        .limit(min(limit, 500))
    )
    return list(rows.scalars())


@router.get("/w/{slug}/messages", response_model=list[MessageOut])
async def list_messages(ctx: WS, limit: int = 100) -> list[Message]:
    rows = await ctx.db.execute(
        select(Message)
        .where(Message.workspace_id == ctx.workspace_id)
        .order_by(Message.created_at.desc())
        .limit(min(limit, 500))
    )
    return list(rows.scalars())
