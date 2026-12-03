"""POST /api/feedback: the profile page's feedback and support form. Stored owner-scoped; the text is never logged."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db import session_dep
from backend.core.errors import Conflict, RateLimited
from backend.core.models import Feedback
from backend.security.auth import Principal, get_principal

router = APIRouter(prefix="/api/feedback", tags=["feedback"])
DAILY_LIMIT = 20  # per user, so the form can't be used to flood the table


class FeedbackIn(BaseModel):
    kind: Literal["feedback", "support"]
    text: str = Field(min_length=1, max_length=4000)


class FeedbackOut(BaseModel):
    ok: bool = True


@router.post("")
async def send_feedback(
    body: FeedbackIn, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> FeedbackOut:
    """Saves one message from the signed-in user."""
    text = body.text.strip()
    if not text:
        raise Conflict("empty", "Write a message first.")
    today = await db.scalar(
        select(func.count())
        .select_from(Feedback)
        .where(Feedback.owner_id == p.owner_id, Feedback.created_at > datetime.now(UTC) - timedelta(days=1))
    )
    if (today or 0) >= DAILY_LIMIT:
        raise RateLimited()
    db.add(Feedback(owner_id=p.owner_id, workspace_id=p.workspace_id, kind=body.kind, text=text))
    await db.commit()
    return FeedbackOut()
