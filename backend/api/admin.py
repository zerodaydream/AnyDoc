"""Admin-only maintenance endpoints (see security/admin.py for the gate).

DELETE /api/admin/documents/{id}: removes a document for good (core/purge.py), whatever conversations it has.
Scoped to the caller's owner and workspace. A document still being ingested must be cancelled first.
GET/POST/DELETE /api/admin/invites: the emails allowed in while sign-up is closed (AUTH_SIGNUP_OPEN false).
POST /api/admin/plans: give an account Pro for some days (beta testers, support), or end it, until billing exists.
"""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import get_settings
from backend.core.db import system_session_dep
from backend.core.errors import NotFound
from backend.core.models import Document, Invite, Subscription, User
from backend.core.purge import ensure_not_busy, purge_document
from backend.security import supabase
from backend.security.admin import require_admin
from backend.security.auth import Principal, get_principal, session_dep

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(
    document_id: uuid.UUID, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> Response:
    found = await db.scalar(
        select(Document.id).where(
            Document.id == document_id, Document.owner_id == p.owner_id, Document.workspace_id == p.workspace_id
        )
    )
    if found is None:
        raise NotFound()
    await ensure_not_busy(db, p, document_id)
    await purge_document(db, p, document_id, reason="admin")
    return Response(status_code=204)


class InviteIn(BaseModel):
    email: str = Field(max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@router.get("/invites")
async def list_invites(db: AsyncSession = Depends(system_session_dep)) -> list[str]:
    return list(await db.scalars(select(Invite.email).order_by(Invite.email)))


@router.post("/invites")
async def add_invite(body: InviteIn, db: AsyncSession = Depends(system_session_dep)) -> dict[str, object]:
    """Put the email on the list; with Supabase and a secret key, also email the invite link."""
    email = body.email.strip().lower()
    if await db.get(Invite, email) is None:
        db.add(Invite(email=email))
        await db.commit()
    s = get_settings()
    if s.auth_provider != "supabase" or not s.supabase_secret_key:
        return {"email": email, "email_sent": False, "note": "On the list. They sign up with this email."}
    if await supabase.send_invite(email):
        return {"email": email, "email_sent": True, "note": "Invite email sent."}
    return {"email": email, "email_sent": False, "note": "Already has an account: they can sign in."}


@router.delete("/invites/{email}", status_code=204)
async def remove_invite(email: str, db: AsyncSession = Depends(system_session_dep)) -> Response:
    """Stops new sign-ins for this email; an account already created keeps working."""
    invite = await db.get(Invite, email.lower())
    if invite is not None:
        await db.delete(invite)
        await db.commit()
    return Response(status_code=204)


class PlanIn(BaseModel):
    email: str = Field(max_length=320)
    plan: str = Field(pattern=r"^(pro|free)$")
    days: int = Field(default=365, ge=1, le=3660)


@router.post("/plans")
async def set_plan(body: PlanIn, db: AsyncSession = Depends(system_session_dep)) -> dict[str, object]:
    """Pro for `days` from now, or Free (ends the current plan). Replaces whatever the account had."""
    user = await db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if user is None:
        raise NotFound("Account")
    sub = await db.get(Subscription, user.id)
    end = datetime.now(UTC) + timedelta(days=body.days) if body.plan == "pro" else datetime.now(UTC)
    if sub is None:
        sub = Subscription(owner_id=user.id, plan="pro", status="active", current_period_end=end, provider="admin")
        db.add(sub)
    sub.plan, sub.current_period_end, sub.provider = "pro", end, "admin"
    sub.status = "active" if body.plan == "pro" else "canceled"
    await db.commit()
    return {"email": user.email, "plan": body.plan, "period_end": end.isoformat()}
