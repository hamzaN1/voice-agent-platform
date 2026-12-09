"""Post-call analysis and outbound webhooks."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from vap.models.base import Base, IdMixin, TimestampMixin
from vap.models.business import _ws_fk


class ConversationAnalysis(TimestampMixin, Base):
    """One per conversation, written after it ends."""

    __tablename__ = "conversation_analyses"
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    # pending | done | partial (deterministic checks only: no model key) | failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(80))
    summary: Mapped[str | None] = mapped_column(Text)
    crm_note: Mapped[str | None] = mapped_column(Text)
    intent: Mapped[str | None] = mapped_column(String(80))
    sentiment: Mapped[str | None] = mapped_column(String(16))
    outcome: Mapped[str | None] = mapped_column(String(32))  # the model's reading of the call
    labels: Mapped[list[str]] = mapped_column(ARRAY(String(60)), nullable=False, default=list)
    scorecard: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    qa_score: Mapped[float | None] = mapped_column(Float)
    promises: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    unbacked_promises: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Webhook(IdMixin, TimestampMixin, Base):
    __tablename__ = "webhooks"
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    url: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(String(200))
    events: Mapped[list[str]] = mapped_column(ARRAY(String(60)), nullable=False)
    secret_enc: Mapped[str] = mapped_column(Text, nullable=False)  # Fernet
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class WebhookDelivery(IdMixin, TimestampMixin, Base):
    __tablename__ = "webhook_deliveries"
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    webhook_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("webhooks.id", ondelete="CASCADE"), index=True
    )
    event: Mapped[str] = mapped_column(String(60), nullable=False)
    event_id: Mapped[str] = mapped_column(String(40), nullable=False)  # stable across retries
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # pending | delivered | failed (gave up)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
