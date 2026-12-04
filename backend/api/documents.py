import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.billing import gates
from backend.billing.plans import plan_for
from backend.core.config import get_settings
from backend.core.errors import Conflict, InvalidFile, NotFound
from backend.core.models import AuditLog, Block, Document, DocumentVersion, Subscription
from backend.corrections import service as corrections
from backend.extraction.registry import describe, detect, enabled_handlers, handler_for, upload_limit_mb
from backend.ingestion.pipeline import set_state
from backend.lifecycle import retention
from backend.moderation.screen import BLOCKED
from backend.security.auth import Principal, get_principal, session_dep
from backend.security.ratelimit import per_user
from backend.storage import get_storage
from backend.workers import queue

router = APIRouter(prefix="/api/documents", tags=["documents"])
HEAD_BYTES = 1024


class DocumentOut(BaseModel):
    id: uuid.UUID
    title: str
    filename: str
    format: str | None
    size_bytes: int
    page_count: int | None
    extent: str | None  # size in the format's own unit: "15 pages", "1,240 lines"
    version: int
    status: str
    progress: float
    stage_detail: str | None
    error: dict[str, str] | None
    file_url: str
    renditions_url: str | None  # base URL of files the viewer reads instead of the original (spreadsheet sheets)
    created_at: datetime  # when it was added (uploaded)
    ingested_at: datetime | None  # when it became ready to ask; None until then
    correctable: bool  # the owner can correct its extracted text (an audio transcript)
    corrected_at: datetime | None  # when the owner last corrected it: answers before this saw the older text
    deletes_at: datetime | None = None  # idle-retention deletion date, once within the warning window


def _out(d: Document, v: DocumentVersion, base: str | None = None, deletes_at: datetime | None = None) -> DocumentOut:
    """`base` is where its file and renditions are served (a share link's public routes); default the owner's."""
    base = base or f"/api/documents/{d.id}"
    handler = handler_for(v.detected_format) if v.detected_format else None
    return DocumentOut(
        id=d.id,
        title=d.title,
        filename=v.filename,
        format=v.detected_format,
        size_bytes=v.size_bytes,
        page_count=v.page_count,
        extent=handler.extent(v.page_count, v.meta or {}) if handler else None,
        version=v.version,
        status=v.status,
        progress=v.progress,
        stage_detail=v.stage_detail,
        error={"code": v.error_code, "message": v.error_detail or ""} if v.error_code else None,
        file_url=f"{base}/file",
        renditions_url=f"{base}/renditions" if (v.meta or {}).get("renditions") else None,
        created_at=d.created_at,
        ingested_at=v.updated_at if v.status == "ready" else None,  # "ready" is final: its last update
        correctable=hasattr(handler, "correctable"),
        corrected_at=(v.meta or {}).get("corrected_at"),
        deletes_at=deletes_at,
    )


def document_out(d: Document, v: DocumentVersion, base: str) -> DocumentOut:
    """The document as the viewer needs it, with its files served from `base` (a share link's public routes)."""
    return _out(d, v, base)


async def _load(db: AsyncSession, p: Principal, document_id: uuid.UUID) -> tuple[Document, DocumentVersion]:
    row = (
        await db.execute(
            select(Document, DocumentVersion)
            .join(
                DocumentVersion,
                (DocumentVersion.document_id == Document.id) & (DocumentVersion.version == Document.current_version),
            )
            .where(
                Document.id == document_id,
                Document.owner_id == p.owner_id,
                Document.workspace_id == p.workspace_id,
            )
        )
    ).first()
    if row is None:
        raise NotFound()
    return row[0], row[1]


def _audit(p: Principal, action: str, target: uuid.UUID, **details: Any) -> AuditLog:
    return AuditLog(
        owner_id=p.owner_id,
        workspace_id=p.workspace_id,
        actor=p.actor,
        action=action,
        target=str(target),
        details=details,
    )


@router.post("", status_code=201, dependencies=[Depends(per_user("upload"))])
async def upload(
    request: Request,
    filename: str = Query(min_length=1, max_length=255),
    p: Principal = Depends(get_principal),
    db: AsyncSession = Depends(session_dep),
) -> DocumentOut:
    """Raw-body upload streamed straight to storage (no multipart buffering)."""
    s = get_settings()
    largest = max([s.max_upload_mb, *(upload_limit_mb(h) for h in enabled_handlers())])
    if int(request.headers.get("content-length") or 0) > largest * 2**20:
        raise InvalidFile("too_large", f"File is larger than {largest} MB.")
    filename = filename.replace("/", "_").replace("\\", "_")

    body = request.stream()
    head = b""
    async for chunk in body:
        head += chunk
        if len(head) >= HEAD_BYTES:
            break
    if not head:
        raise InvalidFile("empty_file", "The file is empty.")
    handler = detect(filename, head)  # extension + magic bytes, before anything is stored
    limit_mb = upload_limit_mb(handler)  # videos get their own cap
    if int(request.headers.get("content-length") or 0) > limit_mb * 2**20:
        raise InvalidFile("too_large", f"{handler.label} files can be up to {limit_mb} MB.")
    plan = await plan_for(db, p.owner_id)
    size = int(request.headers.get("content-length") or 0)
    taken = await gates.upload(db, p.owner_id, plan, handler.name, size)
    if plan.limits.max_file_mb is not None and handler.name not in gates.MEDIA:
        limit_mb = min(limit_mb, plan.limits.max_file_mb)  # the stream stops here even without a Content-Length

    async def all_chunks() -> AsyncIterator[bytes]:
        yield head
        async for chunk in body:
            yield chunk

    try:
        stored = await get_storage().put_stream(all_chunks(), limit_mb * 2**20)
    except BaseException:
        await gates.give_back_all(db, p.owner_id, taken)
        raise
    doc = Document(owner_id=p.owner_id, workspace_id=p.workspace_id, title=filename.rsplit(".", 1)[0][:512])
    db.add(doc)
    await db.flush()
    v = DocumentVersion(
        owner_id=p.owner_id,
        workspace_id=p.workspace_id,
        document_id=doc.id,
        version=1,
        filename=filename,
        storage_key=stored.key,
        sha256=stored.sha256,
        size_bytes=stored.size,
        detected_format=handler.name,
        status="queued",
        progress=0.0,
        stage_detail="Waiting to start",
        meta={"quota": taken} if taken else {},
    )
    db.add(v)
    db.add(_audit(p, "document.upload", doc.id, size=stored.size, format=handler.name))
    await db.commit()
    try:
        v.queue_job_id = await queue.enqueue_ingest(v.id)
        await db.commit()
    except Exception:
        await set_state(
            db,
            v.id,
            "failed",
            error_code="queue_unavailable",
            error_detail="Couldn't start processing. Try again.",
        )
        raise
    return _out(doc, v)


@router.get("")
async def list_documents(
    p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> list[DocumentOut]:
    rows = await db.execute(
        select(Document, DocumentVersion)
        .join(
            DocumentVersion,
            (DocumentVersion.document_id == Document.id) & (DocumentVersion.version == Document.current_version),
        )
        .where(Document.owner_id == p.owner_id, Document.workspace_id == p.workspace_id)
        .where(DocumentVersion.error_code.is_distinct_from(BLOCKED))
        .order_by(Document.created_at.desc())
        .limit(200)
    )
    if not retention.active():
        return [_out(d, v) for d, v in rows]
    sub, now = await db.get(Subscription, p.owner_id), datetime.now(UTC)
    return [
        _out(
            d,
            v,
            deletes_at=retention.shown(retention.scheduled(d.last_opened_at, d.retention_warned_at, sub, now), now),
        )
        for d, v in rows
    ]


@router.get("/{document_id}")
async def get_document(
    document_id: uuid.UUID, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> DocumentOut:
    d, v = await _load(db, p, document_id)
    await retention.touch(db, p, d.id)  # opening it keeps it: no deletion date to show
    return _out(d, v)


def _disposition(filename: str, download: bool = False) -> str:
    kind = "attachment" if download else "inline"
    quoted = quote(filename)
    return f"{kind}; filename*=utf-8''{quoted}" if quoted != filename else f'{kind}; filename="{filename}"'


_CACHED = "private, max-age=31536000, immutable"


async def serve_file(
    v: DocumentVersion, range_header: str | None, download: bool = False, cache: str = _CACHED
) -> StreamingResponse:
    """The original upload, streamed from storage with Range; `download` asks the browser to save it."""
    if v.error_code == BLOCKED:  # a refused file's original is gone
        raise NotFound()
    # The Range header goes through to Drive, so pdf.js loads large files progressively.
    r = await get_storage().open_range(v.storage_key, None if download else range_header)
    return StreamingResponse(
        r.body,
        status_code=r.status,
        media_type=handler_for(v.detected_format or "").media_type,
        headers={
            **r.headers,
            "Content-Disposition": _disposition(v.filename, download),
            "Cache-Control": cache,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{document_id}/file")
async def get_file(
    document_id: uuid.UUID,
    request: Request,
    download: bool = Query(False),
    p: Principal = Depends(get_principal),
    db: AsyncSession = Depends(session_dep),
) -> StreamingResponse:
    _, v = await _load(db, p, document_id)
    return await serve_file(v, request.headers.get("range"), download)


# Rendition extension -> (media type, served with Range). Anything else is gzipped JSON.
_RENDITION_TYPES = {
    ".pdf": ("application/pdf", True),
    ".webp": ("image/webp", False),
    ".m4a": ("audio/mp4", True),
    ".mp4": ("video/mp4", True),
}


@router.get("/{document_id}/renditions/{name}")
async def get_rendition(
    document_id: uuid.UUID,
    name: str,
    request: Request,
    p: Principal = Depends(get_principal),
    db: AsyncSession = Depends(session_dep),
) -> StreamingResponse:
    """A file derived from the original for the viewer, by the name extraction gave it: gzipped JSON, a WebP page
    image, a PDF (rendered slides), an M4A or MP4 (playback); PDF and media are served with Range like the original."""
    _, v = await _load(db, p, document_id)
    return await serve_rendition(v, name, request.headers.get("range"))


async def serve_rendition(
    v: DocumentVersion, name: str, range_header: str | None, cache: str = _CACHED
) -> StreamingResponse:
    """One of the version's renditions by name; 404 for a name extraction didn't make."""
    key = ((v.meta or {}).get("renditions") or {}).get(name)
    if not isinstance(key, str):
        raise NotFound()
    media_type, ranged = _RENDITION_TYPES.get(Path(name).suffix, ("application/json", False))
    r = await get_storage().open_range(key, range_header if ranged else None)
    return StreamingResponse(
        r.body,
        status_code=r.status,
        media_type=media_type,
        headers={
            **r.headers,
            **({"Content-Encoding": "gzip"} if media_type == "application/json" else {}),
            "Cache-Control": cache,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{document_id}/cancel", status_code=202, dependencies=[Depends(per_user("write"))])
async def cancel(
    document_id: uuid.UUID, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> DocumentOut:
    d, v = await _load(db, p, document_id)
    if v.status not in ("queued", "processing", "indexing"):
        raise Conflict("not_cancellable", "Only documents that are still processing can be cancelled.")
    if v.queue_job_id is not None:
        await queue.cancel(v.queue_job_id)
    if v.status == "queued":  # not started: mark now. Running jobs see the abort and mark themselves.
        await set_state(db, v.id, "cancelled", stage_detail=None)
    db.add(_audit(p, "document.cancel", d.id))
    await db.commit()
    await db.refresh(v)
    return _out(d, v)


@router.post("/{document_id}/retry", status_code=202, dependencies=[Depends(per_user("write"))])
async def retry(
    document_id: uuid.UUID, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> DocumentOut:
    d, v = await _load(db, p, document_id)
    if v.status not in ("failed", "cancelled") or v.error_code == BLOCKED:
        raise Conflict("not_retryable", "Only failed or cancelled documents can be retried.")
    await set_state(
        db, v.id, "queued", progress=0.0, stage_detail="Waiting to start", error_code=None, error_detail=None
    )
    v.queue_job_id = await queue.enqueue_ingest(v.id)
    db.add(_audit(p, "document.retry", d.id))
    await db.commit()
    await db.refresh(v)
    return _out(d, v)


@router.get("/{document_id}/corrections")
async def get_corrections(
    document_id: uuid.UUID, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> corrections.CorrectionsOut:
    """The owner's corrections, laid over the extracted text by the viewer (the renditions stay as extracted)."""
    _, v = await _load(db, p, document_id)
    return await corrections.load(db, p, v)


@router.post("/{document_id}/corrections", dependencies=[Depends(per_user("corrections"))])
async def correct(
    document_id: uuid.UUID,
    body: corrections.CorrectionsIn,
    p: Principal = Depends(get_principal),
    db: AsyncSession = Depends(session_dep),
) -> corrections.CorrectionsOut:
    """Change corrections (add, undo, name speakers); search, answers and citations use them at once."""
    _, v = await _load(db, p, document_id)
    return await corrections.apply(db, p, v, body)


class OutlineItem(BaseModel):
    block_id: str
    text: str
    page: int | None
    ref: str
    location: dict[str, Any]


@router.get("/{document_id}/outline")
async def outline(
    document_id: uuid.UUID, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> list[OutlineItem]:
    """Headings in reading order: section navigation and grounded starter questions."""
    _, v = await _load(db, p, document_id)
    return await outline_items(db, p.owner_id, v)


async def outline_items(db: AsyncSession, owner_id: uuid.UUID, v: DocumentVersion) -> list[OutlineItem]:
    """The version's headings, for section navigation."""
    rows = await db.scalars(
        select(Block)
        .where(Block.version_id == v.id, Block.owner_id == owner_id, Block.type == "heading")
        .order_by(Block.ordinal)
        .limit(200)
    )
    return [
        OutlineItem(
            block_id=b.block_id,
            text=(b.section_path[-1] if b.section_path else b.content)[:200],
            page=b.page,
            ref=describe(b.source_location),
            location=b.source_location,
        )
        for b in rows
    ]


class FormatOut(BaseModel):
    name: str
    label: str
    extensions: list[str]
    max_mb: int  # upload cap for this format (videos have their own)


formats_router = APIRouter(prefix="/api/formats", tags=["documents"])


@formats_router.get("")
async def formats() -> list[FormatOut]:
    """What can be uploaded. The upload UI reads this, so a new format needs no frontend change there."""
    return [
        FormatOut(name=h.name, label=h.label, extensions=list(h.extensions), max_mb=upload_limit_mb(h))
        for h in enabled_handlers()
    ]
