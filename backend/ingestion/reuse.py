"""Reuse an identical upload's index: same owner, same bytes, same format, read by the same code and models.
Blocks, chunks (embeddings included) and renditions are copied in SQL, so a re-upload is ready in moments."""

import functools
import hashlib
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import exists, insert, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import get_settings
from backend.core.models import Block, Chunk, Correction, DocumentVersion

# Everything that shapes what a file becomes once read and indexed. Any change here stops reuse.
_READERS = ("document_ir", "extraction", "indexing", "moderation", "ocr", "transcription", "vision")
_BLOCK_COLS = (
    *("block_id", "ordinal", "page", "type", "content", "source_location", "format_metadata"),
    *("confidence", "section_path", "token_estimate"),
)
_CHUNK_COLS = ("ordinal", "block_ids", "text", "embedding", "embedding_model")
_OWN = ("quota", "corrected_at")  # per-version meta, never copied


@functools.cache
def _code() -> str:
    h = hashlib.sha256()
    root = Path(__file__).parents[1]
    for part in _READERS:
        for f in sorted((root / part).rglob("*.py")):
            h.update(f.read_bytes())
    return h.hexdigest()


def stamp(vision: bool) -> str:
    """Fingerprint of the reading code, the models, the plan's vision setting and whether uploads are virus-scanned
    (an unscanned twin is never reused once scanning is on), kept in the version's meta."""
    s = get_settings()
    scanned = bool(s.clamd_address)
    return hashlib.sha256(f"{_code()}|{s.embed_model}|{s.vision_model}|{vision}|{scanned}".encode()).hexdigest()[:16]


async def find_twin(db: AsyncSession, v: DocumentVersion, build: str) -> DocumentVersion | None:
    """The newest ready, uncorrected version of the same bytes for the same owner, built by the same readers."""
    return await db.scalar(
        select(DocumentVersion)
        .where(
            DocumentVersion.owner_id == v.owner_id,
            DocumentVersion.workspace_id == v.workspace_id,
            DocumentVersion.sha256 == v.sha256,
            DocumentVersion.detected_format == v.detected_format,
            DocumentVersion.status == "ready",
            DocumentVersion.id != v.id,
            DocumentVersion.meta["build"].astext == build,
            ~exists().where(Correction.version_id == DocumentVersion.id),
        )
        .order_by(DocumentVersion.created_at.desc())
        .limit(1)
    )


async def copy_index(db: AsyncSession, twin: DocumentVersion, version_id: uuid.UUID) -> dict[str, Any]:
    """Copy the twin's blocks and chunks onto `version_id` (not committed). Returns the meta to keep."""
    for model, cols in ((Block, _BLOCK_COLS), (Chunk, _CHUNK_COLS)):
        src = select(model.owner_id, model.workspace_id, literal(version_id), *(getattr(model, c) for c in cols)).where(
            model.version_id == twin.id
        )
        await db.execute(insert(model).from_select(["owner_id", "workspace_id", "version_id", *cols], src))
    return {k: val for k, val in (twin.meta or {}).items() if k not in _OWN}
