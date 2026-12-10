"""Business profile, employees and their published versions, phone routing."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from vap.models.base import Base, IdMixin, TimestampMixin


def _ws_fk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


class BusinessProfileRow(Base):
    __tablename__ = "business_profiles"
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    profile: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # field path -> source URL (filled by website import in phase 4)
    sources: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class EmployeeStatus(enum.StrEnum):
    draft = "draft"  # never published
    live = "live"  # published, answers calls
    paused = "paused"  # published, but calls get "not available"


class Employee(IdMixin, TimestampMixin, Base):
    __tablename__ = "employees"
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    role: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[EmployeeStatus] = mapped_column(
        Enum(EmployeeStatus, name="employee_status"), nullable=False, default=EmployeeStatus.draft
    )
    draft_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    published_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("employee_versions.id", ondelete="SET NULL", use_alter=True),
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class EmployeeVersion(IdMixin, Base):
    """Immutable snapshot of an employee's config at publish time."""

    __tablename__ = "employee_versions"
    __table_args__ = (UniqueConstraint("employee_id", "version"),)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # The business profile as it was at publish time: a version is reproducible.
    profile: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    compiled_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    tools: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    published_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PhoneEndpoint(IdMixin, TimestampMixin, Base):
    """A number that reaches an employee: an internal extension now, DIDs later."""

    __tablename__ = "phone_endpoints"
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="extension")
    value: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="SET NULL"), index=True
    )


class SipTrunk(IdMixin, TimestampMixin, Base):
    """A workspace's own carrier connection: inbound DIDs and outbound transfers.

    Rendered into Asterisk's PJSIP config by ``vap.telephony.trunks``; the
    password is encrypted here and only decrypted to write that file.
    """

    __tablename__ = "sip_trunks"
    __table_args__ = (UniqueConstraint("workspace_id", name="uq_sip_trunks_workspace"),)
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    host: Mapped[str] = mapped_column(String(253), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False, default=5060)
    transport: Mapped[str] = mapped_column(String(8), nullable=False, default="udp")
    username: Mapped[str] = mapped_column(String(80), nullable=False)
    password_enc: Mapped[str] = mapped_column(Text, nullable=False)
    register: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # The number presented on outbound calls (E.164 digits), if the carrier needs one.
    caller_id: Mapped[str | None] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    apply_error: Mapped[str | None] = mapped_column(Text)

    @property
    def endpoint(self) -> str:
        """The PJSIP endpoint name (stable, unique, not guessable from the slug)."""
        return f"trunk-{self.workspace_id.hex[:12]}"  # == voice.setup.trunk_endpoint_name
