"""API request/response models (also the source of the TypeScript types)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from vap.models import Role


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class SignupIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class UserOut(ORM):
    id: uuid.UUID
    name: str
    email: str


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    timezone: str = "UTC"
    industry: str | None = Field(default=None, max_length=64)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        if v not in available_timezones():
            raise ValueError("Unknown timezone")
        return v


class WorkspacePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    timezone: str | None = None
    industry: str | None = Field(default=None, max_length=64)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        if v is not None and v not in available_timezones():
            raise ValueError("Unknown timezone")
        return v


class WorkspaceOut(ORM):
    id: uuid.UUID
    name: str
    slug: str
    timezone: str
    locale: str
    industry: str | None
    created_at: datetime


class MyWorkspaceOut(WorkspaceOut):
    role: Role


class MeOut(BaseModel):
    user: UserOut
    workspaces: list[MyWorkspaceOut]


class MemberOut(BaseModel):
    user_id: uuid.UUID
    name: str
    email: str
    role: Role
    joined_at: datetime


class MemberPatch(BaseModel):
    role: Role


class InvitationIn(BaseModel):
    email: EmailStr
    role: Role = Role.editor


class InvitationOut(ORM):
    id: uuid.UUID
    email: str
    role: Role
    created_at: datetime
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None


class InvitationCreated(InvitationOut):
    accept_url: str


class InvitationPreview(BaseModel):
    workspace_name: str
    email: str
    role: Role
    expired: bool


class AuditOut(ORM):
    id: uuid.UUID
    actor_user_id: uuid.UUID | None
    action: str
    target_type: str | None
    target_id: str | None
    data: dict[str, Any]
    at: datetime
