from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Cookie, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from vap.api.deps import DB, CurrentUser
from vap.api.schemas import LoginIn, MeOut, MyWorkspaceOut, SignupIn, UserOut, WorkspaceOut
from vap.api.security import (
    SESSION_COOKIE,
    clear_session_cookie,
    create_session,
    delete_session,
    hash_password,
    rate_limit,
    set_session_cookie,
    verify_password,
)
from vap.config import get_settings
from vap.models import Membership, User, Workspace

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/signup", response_model=UserOut, status_code=201)
async def signup(body: SignupIn, request: Request, response: Response, db: DB) -> User:
    limit = get_settings().signup_limit_per_hour
    await rate_limit(f"signup:{_client_ip(request)}", limit=limit, window_s=3600)
    user = User(
        email=body.email.lower(), name=body.name.strip(), password_hash=hash_password(body.password)
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email exists") from None
    set_session_cookie(response, await create_session(user.id))
    return user


@router.post("/login", response_model=UserOut)
async def login(body: LoginIn, request: Request, response: Response, db: DB) -> User:
    email = body.email.lower()
    await rate_limit(f"login:ip:{_client_ip(request)}", limit=30, window_s=900)
    await rate_limit(f"login:email:{email}", limit=10, window_s=900)
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if not verify_password(user.password_hash if user else None, body.password) or not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password")
    set_session_cookie(response, await create_session(user.id))
    return user


@router.post("/logout", status_code=204)
async def logout(
    response: Response, vap_session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None
) -> None:
    await delete_session(vap_session)
    clear_session_cookie(response)


@router.get("/me", response_model=MeOut)
async def me(user: CurrentUser, db: DB) -> MeOut:
    rows = (
        await db.execute(
            select(Workspace, Membership.role)
            .join(Membership, Membership.workspace_id == Workspace.id)
            .where(Membership.user_id == user.id)
            .order_by(Workspace.created_at)
        )
    ).all()
    return MeOut(
        user=UserOut.model_validate(user),
        workspaces=[
            MyWorkspaceOut(**WorkspaceOut.model_validate(ws).model_dump(), role=role)
            for ws, role in rows
        ],
    )
