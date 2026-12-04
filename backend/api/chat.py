"""Chat sessions. Each session is one conversation about one document; its messages are its only context."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.answering.engine import Rewrite, answer_stream
from backend.answering.selection import SelectionIn
from backend.billing import gates
from backend.billing.plans import ProRequired, plan_for
from backend.core.config import clamp_level, get_settings
from backend.core.db import tenant_session
from backend.core.errors import Conflict, NotFound
from backend.core.models import AuditLog, ChatSession, Document, DocumentVersion, Message
from backend.core.purge import ensure_not_busy, purge_document
from backend.lifecycle import retention
from backend.security.auth import Principal, get_principal, session_dep
from backend.security.ratelimit import per_user

router = APIRouter(prefix="/api/sessions", tags=["chat"])


class SessionIn(BaseModel):
    document_id: uuid.UUID


class SessionPatch(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class SessionOut(BaseModel):
    id: uuid.UUID
    title: str | None
    document_id: uuid.UUID
    document_title: str
    document_filename: str  # uploaded name with its extension, shown on hover
    document_status: str
    document_format: str | None  # validated format ("pdf", "pptx"), for the file icon beside the conversation
    created_at: datetime
    updated_at: datetime


RewriteStyle = Literal["detail", "shorter", "simpler"]


class AskIn(BaseModel):
    question: str = ""  # required unless `rewrite_of` is set (the server then uses the saved question)
    model: str | None = None  # None = configured default
    thinking: str | None = None  # None = configured default; "off" = no thinking config
    replace_from: uuid.UUID | None = None  # an earlier question being edited: it and every later message are replaced
    rewrite_of: uuid.UUID | None = None  # an earlier answer: its question is answered again, in `style`, as a new turn
    style: RewriteStyle | None = None
    selection: SelectionIn | None = None  # a region the reader selected in the viewer (Pro)

    @model_validator(mode="after")
    def _allowed(self) -> "AskIn":
        if (self.rewrite_of is None) != (self.style is None):
            raise ValueError("rewrite_of and style go together.")
        if self.selection is not None and self.rewrite_of is not None:
            raise ValueError("A rewrite uses its own question's sources, not a new selection.")
        if self.selection is not None and not (self.selection.text.strip() or self.selection.image):
            raise ValueError("Select some text or an area first.")
        if self.rewrite_of is not None and self.replace_from is not None:
            raise ValueError("An answer can't be rewritten while a question is edited.")
        if self.rewrite_of is None and not self.question.strip():
            raise ValueError("Ask a question.")
        s = get_settings()
        if len(self.question) > s.max_question_chars:
            raise ValueError(f"Questions are limited to {s.max_question_chars} characters.")
        if self.model is not None and self.model not in s.allowed_models:
            raise ValueError(f"Model {self.model!r} is not enabled.")
        if self.thinking is not None and self.thinking != "off" and self.thinking.lower() not in s.thinking_levels:
            raise ValueError(f"Thinking level {self.thinking!r} is not enabled.")
        return self


FeedbackReason = Literal["not_in_document", "wrong_source", "incomplete", "unclear", "other"]


class FeedbackIn(BaseModel):
    """A thumbs up or down on an answer; a down may say what went wrong. `rating=None` clears it."""

    rating: Literal["up", "down"] | None
    reasons: list[FeedbackReason] = Field(default_factory=list, max_length=5)
    note: str = Field(default="", max_length=2000)


class MessageOut(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    status: str
    segments: list[dict[str, Any]]
    reasoning: str | None
    suggestion: str | None = None  # older answers only; newer ones carry follow-ups
    followups: list[str] | None = None
    web: dict[str, Any] | None = None
    model: str | None
    thinking_level: str | None
    thinking_ms: int | None
    error: str | None = None  # why an answer failed, in the reader's words
    feedback: FeedbackIn | None = None
    rewrite: dict[str, Any] | None = None  # on a question asked again in a style: {style}
    selection: dict[str, Any] | None = None  # on a question about a selection: {label, text, area}
    created_at: datetime


def _scoped(p: Principal) -> Any:
    return (
        select(
            ChatSession,
            Document.title,
            DocumentVersion.status,
            DocumentVersion.detected_format,
            DocumentVersion.filename,
        )
        .join(Document, Document.id == ChatSession.document_id)
        .join(
            DocumentVersion,
            (DocumentVersion.document_id == Document.id) & (DocumentVersion.version == Document.current_version),
        )
        .where(ChatSession.owner_id == p.owner_id, ChatSession.workspace_id == p.workspace_id)
    )


def _out(row: Any) -> SessionOut:
    c, title, status, fmt, filename = row
    return SessionOut(
        id=c.id,
        title=c.title,
        document_id=c.document_id,
        document_title=title,
        document_filename=filename,
        document_status=status,
        document_format=fmt,
        created_at=c.created_at,
        updated_at=c.updated_at,
    )


async def _get(db: AsyncSession, p: Principal, session_id: uuid.UUID) -> Any:
    row = (await db.execute(_scoped(p).where(ChatSession.id == session_id))).first()
    if row is None:
        raise NotFound("Conversation")
    return row


def _audit(p: Principal, action: str, target: uuid.UUID) -> AuditLog:
    return AuditLog(owner_id=p.owner_id, workspace_id=p.workspace_id, actor=p.actor, action=action, target=str(target))


@router.get("")
async def list_sessions(
    p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> list[SessionOut]:
    rows = await db.execute(_scoped(p).order_by(ChatSession.updated_at.desc()).limit(300))
    return [_out(r) for r in rows]


@router.post("", status_code=201, dependencies=[Depends(per_user("write"))])
async def create_session(
    body: SessionIn, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> SessionOut:
    owned = await db.scalar(
        select(Document.id).where(
            Document.id == body.document_id, Document.owner_id == p.owner_id, Document.workspace_id == p.workspace_id
        )
    )
    if owned is None:
        raise NotFound()
    await gates.new_session(db, p.owner_id, await plan_for(db, p.owner_id))
    chat = ChatSession(owner_id=p.owner_id, workspace_id=p.workspace_id, document_id=body.document_id)
    db.add(chat)
    await db.flush()
    db.add(_audit(p, "session.create", chat.id))
    await db.commit()
    return _out(await _get(db, p, chat.id))


@router.patch("/{session_id}", dependencies=[Depends(per_user("write"))])
async def rename_session(
    session_id: uuid.UUID,
    body: SessionPatch,
    p: Principal = Depends(get_principal),
    db: AsyncSession = Depends(session_dep),
) -> SessionOut:
    chat = (await _get(db, p, session_id))[0]
    chat.title = " ".join(body.title.split())
    await db.commit()
    return _out(await _get(db, p, session_id))


class DeletedOut(BaseModel):
    document_deleted: bool  # this was the document's last conversation, so the document went too


@router.delete("/{session_id}", dependencies=[Depends(per_user("write"))])
async def delete_session(
    session_id: uuid.UUID, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> DeletedOut:
    """Hard delete: the conversation and its messages. When no other conversation is about the same document, the
    document goes too: its original file, extracted text and search index (core/purge.py). Nothing is soft-deleted."""
    chat = (await _get(db, p, session_id))[0]
    others = await db.scalar(
        select(func.count())
        .select_from(ChatSession)
        .where(
            ChatSession.document_id == chat.document_id,
            ChatSession.id != chat.id,
            ChatSession.owner_id == p.owner_id,
        )
    )
    last = not others
    if last:
        await ensure_not_busy(db, p, chat.document_id)  # nothing is deleted while ingestion still writes rows
    document_id = chat.document_id
    await db.delete(chat)  # messages cascade
    db.add(_audit(p, "session.delete", session_id))
    await db.commit()
    if last:
        await purge_document(db, p, document_id, reason="last_conversation_deleted")
    return DeletedOut(document_deleted=last)


@router.get("/{session_id}/messages")
async def history(
    session_id: uuid.UUID, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> list[MessageOut]:
    session = (await _get(db, p, session_id))[0]
    await retention.touch(db, p, session.document_id)  # opening a conversation opens its document
    rows = await db.scalars(
        select(Message)
        .where(Message.session_id == session_id, Message.owner_id == p.owner_id)
        .order_by(Message.created_at)
        .limit(500)
    )
    return [
        MessageOut(
            id=m.id,
            role=m.role,
            content=m.content,
            status=m.status,
            segments=m.segments,
            reasoning=m.reasoning,
            suggestion=m.suggestion,
            followups=m.followups,
            web=m.web,
            model=m.usage.get("model"),
            thinking_level=m.usage.get("thinking_level"),
            thinking_ms=m.usage.get("thinking_ms"),
            error=(m.usage.get("error") or {}).get("message")
            or ("Something went wrong while answering. Try asking again." if m.status == "error" else None),
            feedback=FeedbackIn.model_validate(m.feedback) if m.feedback else None,
            rewrite=m.rewrite,
            selection=m.selection,
            created_at=m.created_at,
        )
        for m in rows
    ]


@router.put("/{session_id}/messages/{message_id}/feedback", dependencies=[Depends(per_user("write"))])
async def rate_answer(
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    body: FeedbackIn,
    p: Principal = Depends(get_principal),
    db: AsyncSession = Depends(session_dep),
) -> FeedbackIn:
    """Saves (or clears) the reader's rating of one of their answers. The note is stored, never logged."""
    await _get(db, p, session_id)
    m = await db.scalar(
        select(Message).where(
            Message.id == message_id,
            Message.session_id == session_id,
            Message.owner_id == p.owner_id,
            Message.role == "assistant",
        )
    )
    if m is None:
        raise NotFound("Answer")
    if body.rating is None:
        m.feedback = None
    else:
        if body.rating == "up":
            body = FeedbackIn(rating="up")  # reasons and notes describe a problem
        m.feedback = body.model_dump() | {"note": body.note.strip()}
    await db.commit()
    return FeedbackIn.model_validate(m.feedback) if m.feedback else body


async def _truncate(db: AsyncSession, p: Principal, session_id: uuid.UUID, question_id: uuid.UUID) -> None:
    """Editing a question: it and everything after it go, so the edited one is asked in its place."""
    asked = await db.scalar(
        select(Message.created_at).where(
            Message.id == question_id,
            Message.session_id == session_id,
            Message.owner_id == p.owner_id,
            Message.role == "user",
        )
    )
    if asked is None:
        raise NotFound("Question")
    await db.execute(
        delete(Message).where(
            Message.session_id == session_id, Message.owner_id == p.owner_id, Message.created_at >= asked
        )
    )
    db.add(_audit(p, "message.edit", question_id))
    await db.commit()


async def _rewrite(db: AsyncSession, p: Principal, session_id: uuid.UUID, body: AskIn) -> tuple[str, Rewrite]:
    """The saved question behind an earlier answer, and what to rewrite it from. 404 if the answer isn't this
    conversation's, 409 if it has no text (an abstention keeps the answer it gave)."""
    answer = await db.scalar(
        select(Message).where(
            Message.id == body.rewrite_of,
            Message.session_id == session_id,
            Message.owner_id == p.owner_id,
            Message.role == "assistant",
        )
    )
    if answer is None:
        raise NotFound("Answer")
    question = await db.scalar(
        select(Message.content)
        .where(
            Message.session_id == session_id,
            Message.owner_id == p.owner_id,
            Message.role == "user",
            Message.created_at < answer.created_at,
        )
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    if question is None or not answer.content.strip():
        raise Conflict("nothing_to_rewrite", "This answer has nothing to rewrite.")
    cited = sorted({c["block_id"] for seg in answer.segments for c in seg.get("citations", [])})
    assert body.style is not None
    return question, Rewrite(body.style, answer.content, cited)


_REFUNDED = {"not_found", "not_ready", "answer_failed", "llm_busy", "unsupported_option"}  # our failure, not a use


@router.post("/{session_id}/messages", dependencies=[Depends(per_user("ask"))])
async def ask(
    session_id: uuid.UUID,
    body: AskIn,
    p: Principal = Depends(get_principal),
    db: AsyncSession = Depends(session_dep),
) -> StreamingResponse:
    plan = await plan_for(db, p.owner_id)
    # Plan checks run before streaming, so a refusal is a plain 403/429 the composer can show.
    if body.selection is not None and not plan.limits.ask_selection:
        raise ProRequired("Asking about a selection needs Pro.")
    model, chosen = gates.pick(plan, body.model, body.thinking)
    taken = await gates.question(db, p.owner_id, plan, model)
    question, rewrite = body.question.strip(), None
    document_id = await db.scalar(
        select(ChatSession.document_id).where(ChatSession.id == session_id, ChatSession.owner_id == p.owner_id)
    )
    if document_id is not None:  # a missing session is reported by the answer stream
        await retention.touch(db, p, document_id)
    try:
        if body.replace_from is not None:
            await _truncate(db, p, session_id, body.replace_from)
        if body.rewrite_of is not None:
            question, rewrite = await _rewrite(db, p, session_id, body)
    except (NotFound, Conflict):
        await gates.give_back_all(db, p.owner_id, taken)  # nothing was asked
        raise

    # The stream outlives this request's DB session, so later counting opens its own.
    async def web_allowed() -> bool:
        async with tenant_session(p.owner_id, p.workspace_id) as own:
            return await gates.web_search(own, p.owner_id, plan)

    async def sse() -> AsyncIterator[str]:
        s = get_settings()
        levels, _ = s.thinking_for(model)
        # Clamp to what this model accepts so the API never sees an unsupported level. A model may default to off.
        thinking = None if chosen == "off" or not levels else clamp_level(chosen or "off", levels)
        failed = False
        try:
            # None keeps the provider's own default; a model is named only when asked for or swapped by the plan.
            named = None if body.model is None and model == s.default_model else model
            async for e in answer_stream(
                p, session_id, question, named, thinking, web_allowed, rewrite, body.selection
            ):
                failed = failed or (e["event"] == "error" and e["data"].get("code") in _REFUNDED)
                yield f"event: {e['event']}\ndata: {json.dumps(e['data'], separators=(',', ':'))}\n\n"
        finally:
            if failed:
                async with tenant_session(p.owner_id, p.workspace_id) as own:
                    await gates.give_back_all(own, p.owner_id, taken)

    return StreamingResponse(
        sse(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
