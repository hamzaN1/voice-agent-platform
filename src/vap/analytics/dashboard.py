"""Numbers for the overview dashboard and the usage page, computed in Postgres."""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from vap.models import (
    Conversation,
    ConversationAnalysis,
    KnowledgeDocument,
    Message,
    SimRun,
    Turn,
)

OUTCOMES = ("booked", "cancelled", "transferred", "message", "lead", "answered")


async def dashboard(
    s: AsyncSession, workspace_id: uuid.UUID, tz: str, days: int, include_sims: bool = False
) -> dict:
    zone = ZoneInfo(tz)
    today = datetime.now(zone).date()
    start_day = today - timedelta(days=days - 1)
    since = datetime.combine(start_day, datetime.min.time(), zone).astimezone(UTC)
    q = (
        select(Conversation, ConversationAnalysis)
        .outerjoin(ConversationAnalysis, ConversationAnalysis.conversation_id == Conversation.id)
        .where(Conversation.workspace_id == workspace_id, Conversation.started_at >= since)
    )
    if not include_sims:
        q = q.where(Conversation.channel != "simulation")
    rows = (await s.execute(q)).all()

    per_day: dict[date, Counter] = defaultdict(Counter)
    outcomes: Counter = Counter()
    intents: Counter = Counter()
    labels: Counter = Counter()
    sentiments: Counter = Counter()
    per_emp: dict[str, dict] = {}
    seconds, qa, unbacked = 0.0, [], 0
    for conv, a in rows:
        day = conv.started_at.astimezone(zone).date()
        outcome = conv.outcome or "answered"
        per_day[day][outcome] += 1
        outcomes[outcome] += 1
        dur = (conv.ended_at - conv.started_at).total_seconds() if conv.ended_at else 0.0
        seconds += dur
        name = (conv.meta or {}).get("employee_name") or "Unknown"
        e = per_emp.setdefault(
            name, {"employee": name, "calls": 0, "booked": 0, "seconds": 0.0, "qa": []}
        )
        e["calls"] += 1
        e["booked"] += outcome == "booked"
        e["seconds"] += dur
        if a:
            if a.intent:
                intents[a.intent] += 1
            labels.update(a.labels or [])
            if a.sentiment:
                sentiments[a.sentiment] += 1
            if a.qa_score is not None:
                qa.append(a.qa_score)
                e["qa"].append(a.qa_score)
            unbacked += a.unbacked_promises

    tq = (
        select(
            func.percentile_cont(0.5).within_group(Turn.ttfa_ms),
            func.percentile_cont(0.95).within_group(Turn.ttfa_ms),
            func.count(Turn.ttfa_ms),
        )
        .join(Conversation, Conversation.id == Turn.conversation_id)
        .where(
            Turn.workspace_id == workspace_id,
            Conversation.started_at >= since,
            Turn.ttfa_ms.is_not(None),
            Turn.idx > 0,  # the greeting is pre-rendered, not a reply
        )
    )
    if not include_sims:
        tq = tq.where(Conversation.channel != "simulation")
    p50, p95, n_turns = (await s.execute(tq)).one()

    n = len(rows)
    series = []
    for i in range(days):
        d = start_day + timedelta(days=i)
        c = per_day.get(d, Counter())
        series.append(
            {"date": d.isoformat(), "total": sum(c.values()), **{o: c[o] for o in OUTCOMES}}
        )
    return {
        "days": days,
        "conversations": n,
        "minutes": round(seconds / 60, 1),
        "avg_duration_s": round(seconds / n) if n else None,
        "outcomes": {o: outcomes[o] for o in OUTCOMES},
        "qa_avg": round(sum(qa) / len(qa), 1) if qa else None,
        "qa_count": len(qa),
        "unbacked_promises": unbacked,
        "ttfa_p50_ms": round(p50) if p50 is not None else None,
        "ttfa_p95_ms": round(p95) if p95 is not None else None,
        "ttfa_turns": n_turns,
        "sentiment": dict(sentiments),
        "top_intents": intents.most_common(6),
        "top_labels": labels.most_common(8),
        "series": series,
        "employees": sorted(
            (
                {
                    "employee": e["employee"],
                    "calls": e["calls"],
                    "booked": e["booked"],
                    "minutes": round(e["seconds"] / 60, 1),
                    "qa_avg": round(sum(e["qa"]) / len(e["qa"]), 1) if e["qa"] else None,
                }
                for e in per_emp.values()
            ),
            key=lambda e: -e["calls"],
        ),
    }


async def usage(s: AsyncSession, workspace_id: uuid.UUID, tz: str) -> dict:
    """This calendar month (in the workspace's time zone)."""
    zone = ZoneInfo(tz)
    now = datetime.now(zone)
    since = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    dur = func.extract("epoch", Conversation.ended_at - Conversation.started_at)
    by_channel = (
        await s.execute(
            select(Conversation.channel, func.count(), func.coalesce(func.sum(dur), 0))
            .where(Conversation.workspace_id == workspace_id, Conversation.started_at >= since)
            .group_by(Conversation.channel)
        )
    ).all()
    analyses = (
        await s.execute(
            select(func.count())
            .select_from(ConversationAnalysis)
            .where(
                ConversationAnalysis.workspace_id == workspace_id,
                ConversationAnalysis.created_at >= since,
                ConversationAnalysis.model.is_not(None),
            )
        )
    ).scalar_one()
    sim_runs = (
        await s.execute(
            select(func.count())
            .select_from(SimRun)
            .where(SimRun.workspace_id == workspace_id, SimRun.created_at >= since)
        )
    ).scalar_one()
    messages = (
        await s.execute(
            select(func.count())
            .select_from(Message)
            .where(Message.workspace_id == workspace_id, Message.created_at >= since)
        )
    ).scalar_one()
    docs, chunks = (
        await s.execute(
            select(func.count(), func.coalesce(func.sum(KnowledgeDocument.chunks), 0)).where(
                KnowledgeDocument.workspace_id == workspace_id
            )
        )
    ).one()
    return {
        "period_start": since.isoformat(),
        "channels": {
            ch: {"conversations": n, "minutes": round(float(secs) / 60, 1)}
            for ch, n, secs in by_channel
        },
        "analyses": analyses,
        "simulation_runs": sim_runs,
        "messages_and_leads": messages,
        "knowledge_documents": docs,
        "knowledge_passages": int(chunks),
    }
