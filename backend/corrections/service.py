"""Owner corrections to a document's extracted text (format-free). The format says which rendition they apply to
(`handler.correctable`) and rebuilds its blocks (`handler.correct`); this module keeps them, swaps the index in one
transaction and re-embeds only chunks whose text changed. The original and its renditions are never touched."""

import asyncio
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.errors import AppError, Conflict
from backend.core.models import AuditLog, Block, Correction, DocumentVersion
from backend.document_ir.models import IRBlock
from backend.extraction.registry import handler_for
from backend.indexing.store import known_embeddings, write_blocks, write_chunks
from backend.security.auth import Principal
from backend.storage import get_storage


class Edit(BaseModel):
    start: int = Field(ge=0)  # format word indices [start, end)
    end: int = Field(gt=0)
    text: str = Field(max_length=500)  # empty removes the words


class CorrectionsOut(BaseModel):
    revision: int
    edits: list[Edit]
    speakers: dict[str, str]
    updated_at: datetime | None


class CorrectionsIn(BaseModel):
    revision: int  # the revision the editor last saw; a change made elsewhere since is refused
    edits: list[Edit] = Field(default_factory=list, max_length=5000)  # added; replace edits they cover
    revert: list[int] = Field(default_factory=list, max_length=5000)  # starts of edits to undo
    revert_all: bool = False
    speakers: dict[str, str | None] = Field(default_factory=dict, max_length=50)  # a name, or None to drop it


class Uncorrectable(AppError):
    status_code = 409


def merge(current: list[dict[str, Any]], add: list[Edit], revert: set[int]) -> list[dict[str, Any]]:
    """Apply undo, then each added edit, which replaces the edits it covers. Partly overlapping is refused: the
    editor always widens a change to whole earlier edits."""
    kept = [e for e in current if e["start"] not in revert]
    for n in add:
        if n.end <= n.start:
            raise Uncorrectable("bad_range", "A correction must cover at least one word.")
        hit = [e for e in kept if e["start"] < n.end and n.start < e["end"]]
        if any(e["start"] < n.start or e["end"] > n.end for e in hit):
            raise Uncorrectable("overlap", "This change overlaps another correction. Undo that one first.")
        kept = [e for e in kept if e not in hit] + [n.model_dump()]
    return sorted(kept, key=lambda e: e["start"])


def out(c: Correction | None) -> CorrectionsOut:
    if c is None:
        return CorrectionsOut(revision=0, edits=[], speakers={}, updated_at=None)
    return CorrectionsOut(
        revision=c.revision, edits=[Edit(**e) for e in c.edits], speakers=c.speakers, updated_at=c.updated_at
    )


async def load(db: AsyncSession, p: Principal, v: DocumentVersion) -> CorrectionsOut:
    return out(
        await db.scalar(select(Correction).where(Correction.version_id == v.id, Correction.owner_id == p.owner_id))
    )


async def apply(db: AsyncSession, p: Principal, v: DocumentVersion, body: CorrectionsIn) -> CorrectionsOut:
    """Validate and store the change, rebuild the version's blocks and swap its chunks, all in one transaction."""
    handler = handler_for(v.detected_format or "")
    source_name, correct = getattr(handler, "correctable", None), getattr(handler, "correct", None)
    if source_name is None or correct is None:
        raise Uncorrectable("not_correctable", "This kind of document can't be corrected.")
    # Lock the version: corrections to one document apply one at a time.
    locked = await db.scalar(
        select(DocumentVersion)
        .where(DocumentVersion.id == v.id, DocumentVersion.owner_id == p.owner_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or locked.status != "ready":
        raise Conflict("not_ready", "Corrections can be made once the document is ready.")
    row = await db.scalar(select(Correction).where(Correction.version_id == v.id))
    if (row.revision if row else 0) != body.revision:
        raise Conflict("stale", "The transcript was changed elsewhere. Reload to see the latest version.")

    edits = merge([] if body.revert_all or row is None else row.edits, body.edits, set(body.revert))
    names = {} if body.revert_all or row is None else dict(row.speakers)
    for k, name in body.speakers.items():
        clean = " ".join((name or "").split())
        if clean:
            names[k] = clean
        else:
            names.pop(k, None)
    if not all(k.isdigit() for k in names):
        raise Uncorrectable("bad_speaker", "Unknown speaker.")

    key = (locked.meta or {}).get("renditions", {}).get(source_name)
    if not isinstance(key, str):
        raise Uncorrectable("not_correctable", "This document has nothing to correct.")
    async with get_storage().local_path(key) as path:
        source = await asyncio.to_thread(path.read_bytes)
    rows = (await db.scalars(select(Block).where(Block.version_id == v.id).order_by(Block.ordinal))).all()
    current = [
        IRBlock(
            block_id=b.block_id,
            ordinal=b.ordinal,
            type=b.type,
            content=b.content,
            page=b.page,
            source_location=b.source_location,
            format_metadata=b.format_metadata,
            confidence=b.confidence,
            section_path=b.section_path,
        )
        for b in rows
    ]
    # The handler returns every block of the version: a video keeps its on-screen text blocks beside the transcript.
    pairs = {int(k): n for k, n in names.items()}
    kept, blocks = await asyncio.to_thread(correct, source, edits, pairs, current)

    owner = {"owner_id": v.owner_id, "workspace_id": v.workspace_id, "version_id": v.id}
    reuse = await known_embeddings(db, v.id)
    await write_blocks(db, owner, blocks, commit=False)
    await write_chunks(db, owner, blocks, reuse=reuse, commit=False)
    if row is None:
        row = Correction(owner_id=v.owner_id, workspace_id=v.workspace_id, version_id=v.id, revision=0)
        db.add(row)
    row.edits, row.speakers, row.revision, row.updated_at = kept, names, row.revision + 1, func.now()
    # When the text last changed, so answers given before it can say so. Keeps updated_at (it dates the ingestion).
    await db.execute(
        update(DocumentVersion)
        .where(DocumentVersion.id == v.id)
        .values(
            meta=DocumentVersion.meta.op("||")(func.jsonb_build_object("corrected_at", func.now())),
            updated_at=DocumentVersion.updated_at,
        )
    )
    db.add(
        AuditLog(
            owner_id=p.owner_id,
            workspace_id=p.workspace_id,
            actor=p.actor,
            action="document.correct",
            target=str(v.document_id),
            details={"edits": len(kept), "speakers": len(names), "revision": row.revision},  # counts, no content
        )
    )
    await db.commit()
    await db.refresh(row)
    return out(row)
