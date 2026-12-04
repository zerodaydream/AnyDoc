"""POST /api/feedback: the profile page's feedback and support form. Stored owner-scoped; the text is never logged."""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.errors import Conflict
from backend.core.models import Feedback
from backend.security.auth import Principal, get_principal, session_dep
from backend.security.ratelimit import per_user

router = APIRouter(prefix="/api/feedback", tags=["feedback"])


class FeedbackIn(BaseModel):
    kind: Literal["feedback", "support"]
    text: str = Field(min_length=1, max_length=4000)


class FeedbackOut(BaseModel):
    ok: bool = True


@router.post("", dependencies=[Depends(per_user("feedback"))])
async def send_feedback(
    body: FeedbackIn, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> FeedbackOut:
    """Saves one message from the signed-in user."""
    text = body.text.strip()
    if not text:
        raise Conflict("empty", "Write a message first.")
    db.add(Feedback(owner_id=p.owner_id, workspace_id=p.workspace_id, kind=body.kind, text=text))
    await db.commit()
    return FeedbackOut()
