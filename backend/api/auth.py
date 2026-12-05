"""Sign-in endpoints. The browser signs in with Supabase directly (Google, email); these cover what it can't do alone:
the media cookie, username sign-in, reset by username, and the account's own details."""

import time
from dataclasses import asdict
from datetime import datetime
from typing import Any

import jwt
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.billing import gates
from backend.billing.plans import PlanState, plan_for
from backend.core.config import get_settings
from backend.core.db import system_session_dep
from backend.core.errors import AppError, Unauthorized
from backend.core.models import Profile, User
from backend.lifecycle.account import locked_until
from backend.security import accounts, supabase
from backend.security.auth import COOKIE, Principal, account_session_dep, get_principal, session_dep
from backend.security.ratelimit import per_ip, per_user

router = APIRouter(tags=["auth"])


class NotSupabase(AppError):
    status_code = 404

    def __init__(self) -> None:
        super().__init__("not_found", "Not found.")


def _require_supabase() -> None:
    if get_settings().auth_provider != "supabase":
        raise NotSupabase()


class AuthConfig(BaseModel):
    provider: str
    supabase_url: str = ""
    supabase_anon_key: str = ""
    signup_open: bool = False
    support_email: str = ""
    deletion_grace_days: int = 7  # how long a deleted account can still be restored


class SignIn(BaseModel):
    identifier: str = Field(min_length=1, max_length=320)  # username (an email goes to Supabase from the browser)
    password: str = Field(min_length=1, max_length=256)


class Recover(BaseModel):
    identifier: str = Field(min_length=1, max_length=320)


class PlanOut(BaseModel):
    plan: str  # free | pro | local
    status: str  # free | trialing | active | past_due | canceled | local
    period_end: datetime | None
    limits: dict[str, Any]  # billing/plans.Limits; None = unlimited
    usage: dict[str, int]  # this period's counters, by metric
    models: list[str] | None  # the only models this plan may pick; None = all


class Me(BaseModel):
    email: str | None
    username: str | None
    workspace_id: str
    provider: str
    plan: PlanOut
    avatar: str | None = None  # picture version (changes with the picture); None = show the initial
    deletion_scheduled_for: datetime | None = None  # set while the account is locked, pending deletion


class UsernameIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)


@router.get("/api/auth/config")
async def auth_config() -> AuthConfig:
    s = get_settings()
    if s.auth_provider != "supabase":
        return AuthConfig(
            provider="local", support_email=s.support_email, deletion_grace_days=s.account_deletion_grace_days
        )
    return AuthConfig(
        provider="supabase",
        supabase_url=s.supabase_url,
        supabase_anon_key=s.supabase_anon_key,
        signup_open=s.auth_signup_open,
        support_email=s.support_email,
        deletion_grace_days=s.account_deletion_grace_days,
    )


@router.post("/api/auth/session", dependencies=[Depends(_require_supabase), Depends(per_ip("auth_session"))])
async def start_session(
    request: Request,
    response: Response,
    p: Principal = Depends(get_principal),
    db: AsyncSession = Depends(account_session_dep),
) -> Me:
    """Copy the bearer token into an httpOnly cookie (path /api) that expires with it, for media requests."""
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header[:7].lower() == "bearer " else ""
    if not token:
        raise Unauthorized()
    # get_principal has just verified this same header token, so reading its expiry unverified is safe.
    claims = jwt.decode(token, options={"verify_signature": False})
    max_age = max(0, int(claims["exp"] - time.time()))
    response.set_cookie(
        COOKIE,
        token,
        max_age=max_age,
        path="/api",
        httponly=True,
        secure=get_settings().auth_cookie_secure,
        samesite="lax",
    )
    return await _me(db, p)


@router.post("/api/auth/logout", status_code=204)
async def end_session(response: Response) -> Response:
    response.delete_cookie(COOKIE, path="/api", httponly=True, secure=get_settings().auth_cookie_secure)
    response.status_code = 204
    return response


@router.post("/api/auth/login", dependencies=[Depends(_require_supabase), Depends(per_ip("sign_in"))])
async def username_sign_in(body: SignIn, db: AsyncSession = Depends(system_session_dep)) -> dict[str, object]:
    """Username + password: look up the email here (never sent to the browser) and sign in with Supabase."""
    email = await accounts.email_for(db, body.identifier)
    if email is None:
        raise Unauthorized("bad_credentials", "Wrong username or password.")
    return await supabase.password_sign_in(email, body.password)


@router.post(
    "/api/auth/recover", status_code=204, dependencies=[Depends(_require_supabase), Depends(per_ip("recover"))]
)
async def recover(body: Recover, db: AsyncSession = Depends(system_session_dep)) -> Response:
    """Send a reset email for a username or email. Always 204: the answer never says whether the account exists."""
    ident = body.identifier.strip()
    email = ident.lower() if "@" in ident else await accounts.email_for(db, ident)
    if email:
        await supabase.send_password_reset(email)
    return Response(status_code=204)


@router.get(
    "/api/auth/username-available", dependencies=[Depends(_require_supabase), Depends(per_ip("username_check"))]
)
async def username_available(name: str, db: AsyncSession = Depends(system_session_dep)) -> dict[str, object]:
    try:
        norm = accounts.normalise_username(name)
    except accounts.BadUsername as e:
        return {"available": False, "reason": e.message}
    free = await accounts.username_free(db, norm)
    return {"available": free, "reason": None if free else "That username is taken."}


@router.get("/api/me")
async def me(p: Principal = Depends(get_principal), db: AsyncSession = Depends(account_session_dep)) -> Me:
    return await _me(db, p)


@router.post("/api/me/username", dependencies=[Depends(_require_supabase), Depends(per_user("write"))])
async def change_username(
    body: UsernameIn, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> Me:
    await accounts.set_username(db, p.owner_id, body.username)
    return await _me(db, p)


async def _me(db: AsyncSession, p: Principal) -> Me:
    provider = get_settings().auth_provider
    user = await db.get(User, p.owner_id) if provider == "supabase" else None
    prof = await db.get(Profile, p.owner_id)
    return Me(
        email=user.email if user else None,
        username=user.username if user else None,
        workspace_id=str(p.workspace_id),
        provider=provider,
        plan=await _plan(db, p),
        avatar=prof.avatar_key[-12:] if prof and prof.avatar_key else None,
        deletion_scheduled_for=await locked_until(p),
    )


def _models_for(state: PlanState) -> list[str] | None:
    """The models this plan may pick, or None for all of them."""
    s, lim = get_settings(), state.limits
    if lim.free_models_only and s.free_models:
        return s.free_models
    if lim.excluded_models:
        return [m for m in s.allowed_models if m not in lim.excluded_models]
    return None


async def _plan(db: AsyncSession, p: Principal) -> PlanOut:
    state = await plan_for(db, p.owner_id)
    return PlanOut(
        plan=state.plan,
        status=state.status,
        period_end=state.period_end,
        limits=asdict(state.limits),
        usage=await gates.snapshot(db, p.owner_id),
        models=_models_for(state),
    )
