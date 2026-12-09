"""Simulations: suites of scenarios run against an employee, and their results."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from vap.models.base import Base, IdMixin, TimestampMixin
from vap.models.business import _ws_fk


class SimSuite(IdMixin, TimestampMixin, Base):
    __tablename__ = "sim_suites"
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Publishing the employee requires a passing run of this suite on the draft.
    gate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class SimScenario(IdMixin, TimestampMixin, Base):
    __tablename__ = "sim_scenarios"
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    suite_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sim_suites.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # The Scenario model (persona, goal, facts, script, expectations), validated in code.
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class SimRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "sim_runs"
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    suite_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sim_suites.id", ondelete="CASCADE"), index=True
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), index=True
    )
    target: Mapped[str] = mapped_column(String(20), nullable=False)  # draft | published
    version: Mapped[int | None] = mapped_column(Integer)
    # The draft config as it was when the run started (so results stay comparable).
    config_hash: Mapped[str | None] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(String(10), nullable=False)  # text | sip
    # script | llm
    caller: Mapped[str] = mapped_column(String(10), nullable=False, default="script")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    error: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    started_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SimResult(IdMixin, TimestampMixin, Base):
    __tablename__ = "sim_results"
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sim_runs.id", ondelete="CASCADE"), index=True
    )
    scenario_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sim_scenarios.id", ondelete="SET NULL")
    )
    scenario_name: Mapped[str] = mapped_column(String(200), nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    checks: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
