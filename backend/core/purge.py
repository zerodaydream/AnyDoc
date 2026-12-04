"""Hard deletion of a document and everything derived from it. Used by the admin endpoint and by deleting the last
conversation about a document.

Rows go by database cascade: versions, blocks, chunks and embeddings, chat sessions, messages. Then each stored
original that no version uses any more is removed (storage is content-addressed: identical uploads share one file).
Nothing is soft-deleted. The audit log keeps that the deletion happened (ids and counts, never content).
"""

import logging
import uuid

from sqlalchemy import Text, cast, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db import system_session
from backend.core.errors import Conflict
from backend.core.models import AuditLog, Document, DocumentVersion, Profile
from backend.security.auth import Principal
from backend.storage import get_storage

log = logging.getLogger(__name__)
BUSY = ("queued", "processing", "indexing")


async def key_in_use(key: str, except_version: uuid.UUID | None = None) -> bool:
    """Whether any owner still refers to a stored file: an original, a rendition or a profile picture. Storage is
    content-addressed across owners, so every delete path asks this (system scope: it must see all owners)."""
    versions = (DocumentVersion.storage_key == key) | cast(DocumentVersion.meta, Text).contains(key)
    if except_version is not None:
        versions &= DocumentVersion.id != except_version
    async with system_session() as db:
        n = await db.scalar(select(func.count()).select_from(DocumentVersion).where(versions))
        pictures = await db.scalar(select(func.count()).select_from(Profile).where(Profile.avatar_key == key))
    return bool(n or pictures)


async def ensure_not_busy(db: AsyncSession, p: Principal, document_id: uuid.UUID) -> None:
    statuses = await db.scalars(
        select(DocumentVersion.status).where(
            DocumentVersion.document_id == document_id, DocumentVersion.owner_id == p.owner_id
        )
    )
    if any(s in BUSY for s in statuses):
        raise Conflict(
            "still_processing", "This document is still being processed. Wait for it to finish or cancel it."
        )


async def purge_document(db: AsyncSession, p: Principal, document_id: uuid.UUID, reason: str) -> None:
    """Delete the caller's document for good and commit. The caller checks ownership and `ensure_not_busy` first."""
    rows = (
        await db.execute(
            select(DocumentVersion.storage_key, DocumentVersion.meta).where(
                DocumentVersion.document_id == document_id, DocumentVersion.owner_id == p.owner_id
            )
        )
    ).all()
    keys = {key for key, _ in rows}
    # Viewer renditions are stored the same way (content-addressed, possibly shared with an identical upload).
    derived = {k for _, meta in rows for k in ((meta or {}).get("renditions") or {}).values() if isinstance(k, str)}
    await db.execute(
        delete(Document).where(
            Document.id == document_id, Document.owner_id == p.owner_id, Document.workspace_id == p.workspace_id
        )
    )
    db.add(
        AuditLog(
            owner_id=p.owner_id,
            workspace_id=p.workspace_id,
            actor=p.actor,
            action="document.delete",
            target=str(document_id),
            details={"versions": len(rows), "reason": reason},
        )
    )
    await db.commit()
    # Files go after the rows are gone, so a failure here leaves an orphan file, never a document without its file.
    for key in keys | derived:
        # Storage-level reference check across all owners: the bytes are shared, nothing about them is returned.
        if not await key_in_use(key):
            try:
                await get_storage().delete(key)
            except Exception:  # noqa: BLE001 - rows are gone; an orphan file is the safe failure
                log.warning("stored_file_delete_failed", extra={"document_id": str(document_id)})
