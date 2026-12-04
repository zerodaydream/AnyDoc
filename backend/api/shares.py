"""Public share links: a read-only snapshot of one answer or a whole conversation, opened by token until it expires.

A "sources" link never gives the document: each citation carries its quote, location label and a short passage. A
"document" link (Pro) also serves the shared version to the viewer, with download, while the owner's plan allows it.
"""

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.answering.engine import session_title
from backend.api.documents import DocumentOut, OutlineItem, document_out, outline_items, serve_file, serve_rendition
from backend.billing.plans import ProRequired, plan_for
from backend.core.config import get_settings
from backend.core.db import system_session_dep
from backend.core.errors import NotFound
from backend.core.models import (
    AccountDeletion,
    AuditLog,
    Block,
    ChatSession,
    Document,
    DocumentVersion,
    Message,
    SharedLink,
)
from backend.corrections import service as corrections
from backend.security import ratelimit
from backend.security.auth import Principal, get_principal, session_dep
from backend.security.ratelimit import per_user

router = APIRouter(prefix="/api/shares", tags=["shares"])
public_router = APIRouter(prefix="/api/public/shares", tags=["shares"])

_CONTEXT = 280  # characters of the passage shown on each side of a cited quote
_MAX_MESSAGES = 500
_TOKEN = Path(pattern=r"^[A-Za-z0-9_-]{16,64}$")
_PUBLIC = "no-store"  # a deleted or expired link stops at once: nothing kept in caches
Access = Literal["sources", "document"]
Theme = Literal["dark", "light"]


class ShareIn(BaseModel):
    session_id: uuid.UUID
    message_id: uuid.UUID | None = None  # an answer: share it and its question; None = the whole conversation
    access: Access = "sources"  # "document" (Pro) also shares the whole file, with download
    theme: Theme = "dark"  # the sharer's theme: the page opens in it until a viewer picks their own


class ShareOut(BaseModel):
    id: uuid.UUID
    token: str
    kind: Literal["message", "thread"]
    access: Access
    theme: Theme
    title: str
    created_at: datetime
    expires_at: datetime


class PublicShareOut(BaseModel):
    kind: Literal["message", "thread"]
    access: Access  # what this visit gets: a document link whose owner left Pro shows sources only
    document: DocumentOut | None  # the viewer's document, with public file URLs (document access only)
    theme: Theme  # the sharer's theme when the link was made
    title: str
    document_title: str
    document_format: str | None
    created_at: datetime
    expires_at: datetime
    messages: list[dict[str, Any]]


class DeletedOut(BaseModel):
    deleted: int


def _out(link: SharedLink) -> ShareOut:
    return ShareOut(
        id=link.id,
        token=link.token,
        kind=link.kind,
        access=link.access,
        theme=link.snapshot.get("theme", "dark"),
        title=link.title,
        created_at=link.created_at,
        expires_at=link.expires_at,
    )


def _audit(p: Principal, action: str, target: str) -> AuditLog:
    return AuditLog(owner_id=p.owner_id, workspace_id=p.workspace_id, actor=p.actor, action=action, target=target)


def _passage(content: str, quote: str) -> dict[str, str] | None:
    """The quote with some text either side, cut at word breaks. None when the quote isn't found verbatim."""
    i = content.find(quote)
    if i < 0:
        i = content.lower().find(quote.lower())
    if i < 0 or not quote:
        return None
    a, b = max(0, i - _CONTEXT), min(len(content), i + len(quote) + _CONTEXT)
    before, after = content[a:i], content[i + len(quote) : b]
    if a > 0:
        before = "…" + before.split(" ", 1)[-1] if " " in before else "…" + before
    if b < len(content):
        after = (after.rsplit(" ", 1)[0] if " " in after else after) + "…"
    return {"before": before, "quote": content[i : i + len(quote)], "after": after}


_HIDDEN = {"kind": "shared", "regions": []}


def _without_locations(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The snapshot with every citation's document location hidden, for sources-only visits."""
    return [
        {
            **m,
            "segments": [
                {**s, "citations": [{**c, "location": _HIDDEN} for c in s.get("citations", [])]}
                for s in m.get("segments", [])
            ],
        }
        if m.get("role") == "assistant"
        else m
        for m in messages
    ]


async def _snapshot(db: AsyncSession, p: Principal, rows: list[Message], located: bool) -> list[dict[str, Any]]:
    """What viewers see: questions, verified answer text, citations as quote + location label + passage, and any
    web answer. Reasoning, suggestions and feedback are left out; document locations only when `located`."""
    ids = {c["block_id"] for m in rows for seg in m.segments for c in seg.get("citations", [])}
    blocks: dict[str, str] = {}
    if ids:
        found = await db.execute(
            select(Block.block_id, Block.content).where(
                Block.block_id.in_(ids), Block.owner_id == p.owner_id, Block.workspace_id == p.workspace_id
            )
        )
        blocks = {bid: content for bid, content in found.all()}
    out: list[dict[str, Any]] = []
    for m in rows:
        if m.role == "user":
            out.append({"id": str(m.id), "role": "user", "content": m.content, "rewrite": m.rewrite})
            continue
        segments = [
            {
                "text": seg["text"],
                "citations": [
                    {
                        "block_id": f"s{i}-{k}",  # opaque: no internal ids leave the server
                        "quote": c["quote"],
                        "page": c.get("page"),
                        "ref": c.get("ref"),
                        "match": c.get("match", "exact"),
                        "score": c.get("score", 0),
                        "flags": c.get("flags", []),
                        "location": c["location"] if located else _HIDDEN,
                        "passage": _passage(blocks.get(c["block_id"], ""), c["quote"]),
                    }
                    for k, c in enumerate(seg.get("citations", []))
                ],
            }
            for i, seg in enumerate(m.segments)
            if seg.get("text") and not seg.get("retracted")
        ]
        web = m.web if m.web and m.web.get("status") == "answered" else None
        out.append({"id": str(m.id), "role": "assistant", "status": m.status, "segments": segments, "web": web})
    return out


@router.post("", status_code=201, dependencies=[Depends(per_user("share_create"))])
async def create_share(
    body: ShareIn, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> ShareOut:
    """Shares an answer (with its question) or the whole conversation as it is now. Sharing the same thing again
    refreshes the snapshot and expiry and keeps the link."""
    chat = await db.scalar(
        select(ChatSession).where(
            ChatSession.id == body.session_id,
            ChatSession.owner_id == p.owner_id,
            ChatSession.workspace_id == p.workspace_id,
        )
    )
    if chat is None:
        raise NotFound("Conversation")
    if body.access == "document" and not (await plan_for(db, p.owner_id)).limits.share_document:
        raise ProRequired("Sharing the whole document is part of Pro.")
    doc = await db.get(Document, chat.document_id)
    scoped = select(Message).where(Message.session_id == chat.id, Message.owner_id == p.owner_id)
    if body.message_id is None:
        rows = list((await db.scalars(scoped.order_by(Message.created_at).limit(_MAX_MESSAGES))).all())
        if not rows:
            raise NotFound("Conversation")
        kind, title = "thread", chat.title or "Conversation"
    else:
        answer = await db.scalar(scoped.where(Message.id == body.message_id, Message.role == "assistant"))
        if answer is None:
            raise NotFound("Answer")
        question = await db.scalar(
            scoped.where(Message.role == "user", Message.created_at < answer.created_at)
            .order_by(Message.created_at.desc())
            .limit(1)
        )
        rows = [m for m in (question, answer) if m is not None]
        kind, title = "message", session_title(question.content) if question else chat.title or "Answer"

    snapshot = {
        "theme": body.theme,
        "document_title": doc.title if doc else "",
        "document_format": None,
        "messages": await _snapshot(db, p, rows, body.access == "document"),
    }
    version_id = None
    if doc is not None:
        current = (
            await db.execute(
                select(DocumentVersion.detected_format, DocumentVersion.filename, DocumentVersion.id).where(
                    DocumentVersion.document_id == doc.id, DocumentVersion.version == doc.current_version
                )
            )
        ).first()
        if current is not None:
            fmt, filename, version_id = current
            snapshot["document_format"] = fmt
            snapshot["document_title"] = filename or doc.title  # the name with its extension, as uploaded
    s = get_settings()
    expires = datetime.now(UTC) + timedelta(
        days=s.share_document_ttl_days if body.access == "document" else s.share_ttl_days
    )
    link = await db.scalar(
        select(SharedLink).where(
            SharedLink.owner_id == p.owner_id,
            SharedLink.session_id == chat.id,
            SharedLink.kind == kind,
            SharedLink.access == body.access,  # one link of each access per answer or conversation
            SharedLink.message_id.is_(None) if body.message_id is None else SharedLink.message_id == body.message_id,
        )
    )
    if link is None:
        link = SharedLink(
            owner_id=p.owner_id,
            workspace_id=p.workspace_id,
            token=secrets.token_urlsafe(24),
            session_id=chat.id,
            message_id=body.message_id,
            kind=kind,
            access=body.access,
        )
        db.add(link)
    link.title, link.snapshot, link.expires_at = title[:200], snapshot, expires
    link.version_id = version_id
    link.created_at = func.now()  # "date shared" moves to this share
    db.add(_audit(p, f"share.create.{body.access}", str(chat.id)))
    await db.commit()
    await db.refresh(link)
    return _out(link)


@router.get("")
async def list_shares(p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)) -> list[ShareOut]:
    """The owner's links that still work, newest first. Expired ones are removed here."""
    await db.execute(delete(SharedLink).where(SharedLink.owner_id == p.owner_id, SharedLink.expires_at <= func.now()))
    await db.commit()
    rows = await db.scalars(
        select(SharedLink)
        .where(SharedLink.owner_id == p.owner_id, SharedLink.workspace_id == p.workspace_id)
        .order_by(SharedLink.created_at.desc())
        .limit(_MAX_MESSAGES)
    )
    return [_out(r) for r in rows]


@router.delete("/{link_id}", dependencies=[Depends(per_user("write"))])
async def delete_share(
    link_id: uuid.UUID, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> DeletedOut:
    """Stops a link working at once. The conversation itself is untouched."""
    gone = await db.execute(
        delete(SharedLink).where(
            SharedLink.id == link_id, SharedLink.owner_id == p.owner_id, SharedLink.workspace_id == p.workspace_id
        )
    )
    if not gone.rowcount:  # type: ignore[attr-defined]
        raise NotFound("Shared link")
    db.add(_audit(p, "share.delete", str(link_id)))
    await db.commit()
    return DeletedOut(deleted=1)


@router.delete("", dependencies=[Depends(per_user("write"))])
async def delete_all_shares(
    p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> DeletedOut:
    """Stops every one of the owner's links working."""
    gone = await db.execute(
        delete(SharedLink).where(SharedLink.owner_id == p.owner_id, SharedLink.workspace_id == p.workspace_id)
    )
    db.add(_audit(p, "share.delete_all", str(p.owner_id)))
    await db.commit()
    return DeletedOut(deleted=gone.rowcount or 0)  # type: ignore[attr-defined]


async def _live(db: AsyncSession, token: str) -> SharedLink:
    link = await db.scalar(
        select(SharedLink).where(
            SharedLink.token == token,
            SharedLink.expires_at > func.now(),
            ~exists().where(AccountDeletion.owner_id == SharedLink.owner_id),  # hidden while deletion is pending
        )
    )
    if link is None:
        raise NotFound("Shared link")
    return link


async def _shared_document(db: AsyncSession, link: SharedLink) -> tuple[Document, DocumentVersion, Principal] | None:
    """The shared version, if this is a document link whose owner's plan still allows it; None otherwise."""
    if link.access != "document" or link.version_id is None:
        return None
    if not (await plan_for(db, link.owner_id)).limits.share_document:
        return None  # the owner left Pro: the link falls back to sources only
    row = (
        await db.execute(
            select(Document, DocumentVersion)
            .join(DocumentVersion, DocumentVersion.document_id == Document.id)
            .where(
                DocumentVersion.id == link.version_id,
                DocumentVersion.status == "ready",  # never a file still being scanned and read, or a refused one
                Document.owner_id == link.owner_id,
                Document.workspace_id == link.workspace_id,
            )
        )
    ).first()
    if row is None:
        return None
    return row[0], row[1], Principal(link.owner_id, link.workspace_id, f"share:{link.id}")


async def _document_or_404(db: AsyncSession, request: Request, token: str) -> tuple[DocumentVersion, Principal]:
    await ratelimit.check("share_file", ratelimit.client_ip(request))
    shared = await _shared_document(db, await _live(db, token))
    if shared is None:
        raise NotFound()
    return shared[1], shared[2]


@public_router.get("/{token}")
async def open_share(
    request: Request,
    response: Response,
    token: str = _TOKEN,
    db: AsyncSession = Depends(system_session_dep),
) -> PublicShareOut:
    """Anyone with the token reads the snapshot, until it expires or the owner deletes it. Not cached or indexed,
    so a deleted link stops at once."""
    await ratelimit.check("share_page", ratelimit.client_ip(request))
    response.headers["Cache-Control"] = _PUBLIC
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    link = await _live(db, token)
    shared = await _shared_document(db, link)
    messages = link.snapshot.get("messages", [])
    return PublicShareOut(
        kind=link.kind,
        access="document" if shared else "sources",
        document=document_out(shared[0], shared[1], f"/api/public/shares/{token}") if shared else None,
        theme=link.snapshot.get("theme", "dark"),
        title=link.title,
        document_title=link.snapshot.get("document_title", ""),
        document_format=link.snapshot.get("document_format"),
        created_at=link.created_at,
        expires_at=link.expires_at,
        messages=messages if shared else _without_locations(messages),
    )


@public_router.get("/{token}/file")
async def shared_file(
    request: Request,
    token: str = _TOKEN,
    download: bool = Query(False),
    db: AsyncSession = Depends(system_session_dep),
) -> StreamingResponse:
    """The shared original (document links only), with Range; `download` saves it under its uploaded name."""
    v, _ = await _document_or_404(db, request, token)
    if download:
        await ratelimit.check("share_download", f"{token}:{ratelimit.client_ip(request)}")
    return await serve_file(v, request.headers.get("range"), download, cache=_PUBLIC)


@public_router.get("/{token}/renditions/{name}")
async def shared_rendition(
    name: str, request: Request, token: str = _TOKEN, db: AsyncSession = Depends(system_session_dep)
) -> StreamingResponse:
    """A viewer file of the shared version (document links only)."""
    v, _ = await _document_or_404(db, request, token)
    return await serve_rendition(v, name, request.headers.get("range"), cache=_PUBLIC)


@public_router.get("/{token}/outline")
async def shared_outline(
    request: Request, token: str = _TOKEN, db: AsyncSession = Depends(system_session_dep)
) -> list[OutlineItem]:
    """Section headings of the shared version (document links only)."""
    v, p = await _document_or_404(db, request, token)
    return await outline_items(db, p.owner_id, v)


@public_router.get("/{token}/corrections")
async def shared_corrections(
    request: Request, token: str = _TOKEN, db: AsyncSession = Depends(system_session_dep)
) -> corrections.CorrectionsOut:
    """The owner's transcript corrections, read-only (document links only)."""
    v, p = await _document_or_404(db, request, token)
    return await corrections.load(db, p, v)
