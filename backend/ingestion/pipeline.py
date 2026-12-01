"""Ingestion: stored original -> sandboxed extract -> vision readings -> IR blocks -> chunks + FTS + embeddings."""

import asyncio
import logging
import uuid
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import get_settings
from backend.core.db import get_sessionmaker
from backend.core.errors import InvalidFile, TransientError
from backend.core.models import Block, Chunk, DocumentVersion
from backend.document_ir.models import ExtractLimits, ExtractResult, IRBlock
from backend.extraction.registry import budget, handler_for, read_end
from backend.extraction.sandbox import run_sandboxed
from backend.indexing.chunker import chunk_blocks
from backend.indexing.embeddings import get_embedder
from backend.observability.tracing import trace_metadata, traced
from backend.storage import get_storage
from backend.vision.service import fill as fill_vision

log = logging.getLogger(__name__)

STATES = (
    "pending",
    "uploading",
    "uploaded",
    "validating",
    "queued",
    "processing",
    "indexing",
    "ready",
    "failed",
    "cancelled",
)
TERMINAL = {"ready", "failed", "cancelled"}
_ALLOWED: dict[str, set[str]] = {
    "pending": {"uploading", "failed", "cancelled"},
    "uploading": {"uploaded", "failed", "cancelled"},
    "uploaded": {"validating", "failed", "cancelled"},
    "validating": {"queued", "failed", "cancelled"},
    "queued": {"processing", "failed", "cancelled"},
    "processing": {"indexing", "failed", "cancelled", "queued"},  # queued: retry after a transient error
    "indexing": {"ready", "failed", "cancelled", "queued"},
    "failed": {"queued"},  # manual retry
    "cancelled": {"queued"},
    "ready": set(),
}
EMBED_BATCH = 64
# Document progress while the file is read: extraction reports 0..1 (extraction/progress.py), shown from READ_START
# to the format's `read_end` (READ_END unless the format says otherwise). Saving and vision sit at `read_end`,
# indexing runs from `read_end` + 0.1 to INDEX_END.
READ_START, READ_END, INDEX_END = 0.1, 0.4, 0.95


class Cancelled(Exception):
    pass


async def show_progress(version_id: uuid.UUID, fraction: float, label: str, end: float = READ_END) -> None:
    """Extraction progress on the document. Only while it is still being read: a late report never overwrites a
    later stage, a cancel, or a higher value."""
    value = READ_START + (end - READ_START) * fraction
    async with get_sessionmaker()() as db:
        await db.execute(
            update(DocumentVersion)
            .where(
                DocumentVersion.id == version_id,
                DocumentVersion.status == "processing",
                DocumentVersion.progress <= value,
            )
            .values(progress=value, stage_detail=label)
        )
        await db.commit()


def _merge_vision(blocks: list[IRBlock], filled: list[IRBlock]) -> list[IRBlock]:
    """Swap vision placeholders for their readings, drop the unfilled ones, renumber ordinals without gaps."""
    by_id = {b.block_id: b for b in filled}
    kept = [by_id.get(b.block_id, b) for b in blocks if b.content or b.block_id in by_id]
    return [b.model_copy(update={"ordinal": i}) for i, b in enumerate(kept)]


async def set_state(db: AsyncSession, version_id: uuid.UUID, state: str, **fields: Any) -> None:
    current = await db.scalar(select(DocumentVersion.status).where(DocumentVersion.id == version_id).with_for_update())
    if current is None:
        raise LookupError(version_id)
    if state != current and state not in _ALLOWED[current]:
        raise ValueError(f"illegal transition {current} -> {state}")
    await db.execute(update(DocumentVersion).where(DocumentVersion.id == version_id).values(status=state, **fields))
    await db.commit()


@traced("ingest", inputs=lambda version_id, **_: {"document_version_id": str(version_id)})
async def ingest(version_id: uuid.UUID, should_abort: Callable[[], bool] = lambda: False) -> None:
    s = get_settings()
    async with get_sessionmaker()() as db:
        v = await db.get(DocumentVersion, version_id)
        if v is None or v.status in TERMINAL:
            return  # idempotent: duplicate or late job
        trace_metadata(document_id=str(v.document_id), document_version=v.version, format=v.detected_format)

        def check() -> None:
            if should_abort():
                raise Cancelled

        try:
            await set_state(
                db,
                version_id,
                "processing",
                progress=READ_START,
                stage_detail="Reading the file",
                error_code=None,
                error_detail=None,
            )
            handler = handler_for(v.detected_format or "")
            timeout_s, mem_mb = budget(handler)
            end = read_end(handler)
            index_from = end + 0.1
            loop = asyncio.get_running_loop()
            reports: list[Future[None]] = []

            def on_progress(fraction: float, label: str) -> None:  # called on the sandbox's waiting thread
                reports.append(asyncio.run_coroutine_threadsafe(show_progress(version_id, fraction, label, end), loop))

            async with get_storage().local_path(v.storage_key) as path:
                result: ExtractResult = await asyncio.to_thread(
                    run_sandboxed,
                    handler.extract,
                    path,
                    ExtractLimits(max_pages=s.max_pages, max_chars=s.max_text_chars),
                    timeout_s=timeout_s,
                    mem_mb=mem_mb,
                    on_progress=on_progress,
                )
            # Every progress write lands before the next stage is set, so none can overwrite it.
            await asyncio.gather(*(asyncio.wrap_future(f) for f in reports), return_exceptions=True)
            check()
            blocks: list[IRBlock] = result.blocks
            vision: dict[str, Any] = {}
            if result.vision:
                await set_state(db, version_id, "processing", progress=end, stage_detail="Looking at pictures")
                filled, vision = await fill_vision(result.vision)
                blocks = _merge_vision(result.blocks, filled)
                check()
            # Viewer renditions (e.g. a workbook's sheets) sit next to the original, content-addressed.
            if result.renditions:
                await set_state(db, version_id, "processing", progress=end, stage_detail="Saving the preview")
            storage = get_storage()
            renditions = {name: (await storage.put_bytes(data)).key for name, data in result.renditions.items()}
            meta = {
                **result.metadata,
                **({"renditions": renditions} if renditions else {}),
                **({"vision": vision} if vision else {}),
            }

            # Retry-safe: wipe partial output of an earlier attempt.
            await db.execute(delete(Chunk).where(Chunk.version_id == version_id))
            await db.execute(delete(Block).where(Block.version_id == version_id))
            owner = {"owner_id": v.owner_id, "workspace_id": v.workspace_id, "version_id": version_id}
            db.add_all(
                Block(
                    **owner,
                    block_id=b.block_id,
                    ordinal=b.ordinal,
                    page=b.page,
                    type=b.type,
                    content=b.content,
                    source_location=b.source_location.model_dump(),
                    format_metadata=b.format_metadata,
                    confidence=b.confidence,
                    section_path=b.section_path,
                    token_estimate=b.token_estimate,
                )
                for b in blocks
            )
            await db.commit()
            await set_state(
                db,
                version_id,
                "indexing",
                progress=index_from,
                stage_detail="Indexing",
                page_count=result.page_count,
                meta=meta,
            )

            drafts = chunk_blocks(blocks)
            embedder = get_embedder()
            for i in range(0, len(drafts), EMBED_BATCH):
                check()
                batch = drafts[i : i + EMBED_BATCH]
                vecs = await embedder.embed_documents([d.text for d in batch])
                db.add_all(
                    Chunk(
                        **owner,
                        ordinal=i + j,
                        block_ids=d.block_ids,
                        text=d.text,
                        embedding=vec,
                        embedding_model=embedder.model_id,
                    )
                    for j, (d, vec) in enumerate(zip(batch, vecs, strict=True))
                )
                await db.commit()
                await db.execute(
                    update(DocumentVersion)
                    .where(DocumentVersion.id == version_id)
                    .values(progress=index_from + (INDEX_END - index_from) * min(1.0, (i + len(batch)) / len(drafts)))
                )
                await db.commit()

            n_blocks = await db.scalar(select(func.count()).select_from(Block).where(Block.version_id == version_id))
            n_chunks = await db.scalar(select(func.count()).select_from(Chunk).where(Chunk.version_id == version_id))
            if not n_blocks or not n_chunks:
                raise InvalidFile("index_empty", "No readable text was found in this file.")
            await set_state(db, version_id, "ready", progress=1.0, stage_detail=None)
            trace_metadata(pages=result.page_count, blocks=n_blocks, chunks=n_chunks)
        except InvalidFile as e:
            await db.rollback()
            await set_state(db, version_id, "failed", error_code=e.code, error_detail=e.message, stage_detail=None)
        except Cancelled:
            await db.rollback()
            await set_state(db, version_id, "cancelled", stage_detail=None)
        except TransientError:
            await db.rollback()
            await set_state(db, version_id, "queued", stage_detail="Retrying")
            raise  # procrastinate retries with backoff
        except Exception:
            log.exception("ingest_failed", extra={"version_id": str(version_id)})
            await db.rollback()
            await set_state(
                db,
                version_id,
                "failed",
                error_code="internal_error",
                error_detail="Processing failed unexpectedly. Try again.",
                stage_detail=None,
            )
