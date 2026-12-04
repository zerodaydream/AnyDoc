"""Ingestion: stored original -> sandboxed extract -> vision readings -> IR blocks -> chunks + FTS + embeddings."""

import asyncio
import logging
import tempfile
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.billing import gates, usage
from backend.billing.plans import plan_for
from backend.core.config import get_settings
from backend.core.db import system_session, tenant_session
from backend.core.errors import InvalidFile, TransientError
from backend.core.models import AuditLog, Block, Chunk, Document, DocumentVersion
from backend.core.purge import key_in_use
from backend.document_ir.models import ExtractLimits, ExtractResult, IRBlock
from backend.extraction.registry import budget, handler_for, read_end
from backend.extraction.sandbox import run_sandboxed
from backend.indexing.store import write_blocks, write_chunks
from backend.ingestion import reuse
from backend.moderation import malware
from backend.moderation.screen import BLOCKED, screen
from backend.observability.tracing import trace_metadata, traced
from backend.storage import get_storage
from backend.storage.base import read_upload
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
# Document progress while the file is read: extraction reports 0..1 (extraction/progress.py), shown from READ_START
# to the format's `read_end` (READ_END unless the format says otherwise). Saving and vision sit at `read_end`,
# indexing runs from `read_end` + 0.1 to INDEX_END.
READ_START, READ_END, INDEX_END = 0.1, 0.4, 0.95
REFUSED = {BLOCKED, malware.MALWARE, malware.UNSCANNABLE}  # nothing of these files is kept


def _format_minutes(fmt: str) -> int:
    s = get_settings()
    return s.max_video_minutes if fmt == "video" else s.max_audio_minutes


async def _give_back(db: AsyncSession, version_id: uuid.UUID, owner_id: uuid.UUID, taken: dict[str, str]) -> None:
    """A file that didn't become ready doesn't count against the plan (uploads, the free audio/video try). Given
    back once: the record is cleared, so a retry that fails again gives nothing more."""
    if not taken:
        return
    for metric, period_key in taken.items():
        await usage.give_back(db, owner_id, metric, period_key)
    meta = await db.scalar(select(DocumentVersion.meta).where(DocumentVersion.id == version_id)) or {}
    await db.execute(update(DocumentVersion).where(DocumentVersion.id == version_id).values(meta={**meta, "quota": {}}))
    await db.commit()


class Cancelled(Exception):
    pass


async def show_progress(version_id: uuid.UUID, fraction: float, label: str, end: float = READ_END) -> None:
    """Extraction progress on the document. Only while it is still being read: a late report never overwrites a
    later stage, a cancel, or a higher value."""
    value = READ_START + (end - READ_START) * fraction
    async with system_session() as db:  # worker job keyed by version id; only this row's progress changes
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


async def forget_blocked(db: AsyncSession, version_id: uuid.UUID, reason: str = BLOCKED) -> None:
    """A refused file keeps nothing: its original goes (unless an identical upload still uses it) and the names it
    came with are blanked. The row stays only so the open conversation can learn why, then is deleted with it."""
    v = await db.get(DocumentVersion, version_id)
    if v is None:
        return
    key = v.storage_key
    doc = await db.get(Document, v.document_id)
    v.filename = "blocked"
    v.meta = {}
    if doc is not None:
        doc.title = "Blocked file"
    db.add(
        AuditLog(
            owner_id=v.owner_id,
            workspace_id=v.workspace_id,
            actor="system",
            action="document.blocked",
            target=str(v.document_id),
            details={"reason": reason},
        )
    )
    await db.commit()
    if not await key_in_use(key, except_version=version_id):
        try:
            await get_storage().delete(key)
        except Exception:  # noqa: BLE001 - an orphan file is the safe failure; the row no longer points users to it
            log.warning("blocked_file_delete_failed", extra={"version_id": str(version_id)})


@traced("ingest", inputs=lambda version_id, **_: {"document_version_id": str(version_id)})
async def ingest(
    version_id: uuid.UUID, should_abort: Callable[[], bool] = lambda: False, final_attempt: bool = False
) -> None:
    """Read, screen and index one version. `final_attempt`: a transient failure now fails it instead of retrying."""
    s = get_settings()
    async with system_session() as sdb:  # the job carries only a version id: find whose it is
        whose = (
            await sdb.execute(
                select(DocumentVersion.owner_id, DocumentVersion.workspace_id).where(DocumentVersion.id == version_id)
            )
        ).first()
    if whose is None:
        return
    async with tenant_session(whose[0], whose[1]) as db:  # everything after runs as that owner, under RLS
        v = await db.get(DocumentVersion, version_id)
        if v is None or v.status in TERMINAL:
            return  # idempotent: duplicate or late job
        trace_metadata(document_id=str(v.document_id), document_version=v.version, format=v.detected_format)

        stopped = threading.Event()  # set when the job's task is cancelled, so the sandbox thread stops its child too

        def check() -> None:
            if stopped.is_set() or should_abort():
                raise Cancelled

        # Read before any rollback expires `v`: what the upload took from the plan, given back if this fails.
        owner_id, taken = v.owner_id, dict((v.meta or {}).get("quota") or {})
        minutes: int | None = None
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
            plan = await plan_for(db, v.owner_id)
            max_pages = min(s.max_pages, plan.limits.max_pages or s.max_pages)
            if handler.name in gates.MEDIA:
                minutes = await gates.media_minutes_left(db, owner_id, plan, taken)
                if minutes == 0:
                    raise InvalidFile("quota_exceeded", "You've used this month's audio and video minutes.")
            build = reuse.stamp(bool(plan.limits.vision))
            if (twin := await reuse.find_twin(db, v, build)) is not None:  # the same file, already read: copy it
                check()
                meta = await reuse.copy_index(db, twin, version_id)
                duration_ms = int(meta.get("duration_ms") or 0)
                if minutes is not None and duration_ms > minutes * 60_000:
                    raise InvalidFile("too_long", "This recording is longer than your plan allows.")
                meta |= {"quota": taken} if taken else {}
                await set_state(db, version_id, "indexing", page_count=twin.page_count, meta=meta)
                await set_state(db, version_id, "ready", progress=1.0, stage_detail=None)
                if handler.name in gates.MEDIA and duration_ms:
                    await gates.media_used(db, owner_id, plan, taken, duration_ms)
                trace_metadata(reused=True)
                return
            timeout_s, mem_mb = budget(handler)
            end = read_end(handler)
            index_from = end + 0.1
            loop = asyncio.get_running_loop()
            reports: list[Future[None]] = []

            def on_progress(fraction: float, label: str) -> None:  # called on the sandbox's waiting thread
                reports.append(asyncio.run_coroutine_threadsafe(show_progress(version_id, fraction, label, end), loop))

            storage = get_storage()
            # The extractor may leave large renditions (a video's playback copy) in `work`; removed on any exit.
            with tempfile.TemporaryDirectory(prefix="everydoc-out-") as work:
                async with read_upload(v.storage_key) as path:
                    if malware.enabled():  # before any parser touches the bytes
                        await set_state(db, version_id, "processing", stage_detail="Checking for viruses")
                        await malware.scan(path)
                        await set_state(db, version_id, "processing", stage_detail="Reading the file")
                    check()
                    result: ExtractResult = await asyncio.to_thread(
                        run_sandboxed,
                        handler.extract,
                        path,
                        ExtractLimits(
                            max_pages=max_pages, max_chars=s.max_text_chars, out_dir=work, max_minutes=minutes
                        ),
                        timeout_s=timeout_s,
                        mem_mb=mem_mb,
                        on_progress=on_progress,
                        check=check,
                    )
                # Every progress write lands before the next stage is set, so none can overwrite it.
                await asyncio.gather(*(asyncio.wrap_future(f) for f in reports), return_exceptions=True)
                check()
                # Before anything leaves the machine or is kept: no vision call, rendition or index for a refused file.
                if result.pictures and s.moderation_enabled:
                    await set_state(db, version_id, "processing", progress=end, stage_detail="Checking pictures")
                await screen(result.pictures)
                blocks: list[IRBlock] = result.blocks
                vision: dict[str, Any] = {}
                if result.vision and plan.limits.vision:  # without vision, pictures keep only their OCR text
                    await set_state(db, version_id, "processing", progress=end, stage_detail="Looking at pictures")
                    filled, vision = await fill_vision(result.vision)
                    blocks = _merge_vision(result.blocks, filled)
                    check()
                # Viewer renditions (e.g. a workbook's sheets) sit next to the original, content-addressed.
                if result.renditions or result.rendition_files:
                    await set_state(db, version_id, "processing", progress=end, stage_detail="Saving the preview")
                gate = asyncio.Semaphore(4)  # a few Drive uploads at once, well under its rate limits

                async def put(data: bytes) -> str:
                    async with gate:
                        return (await storage.put_bytes(data)).key

                keys = await asyncio.gather(*(put(data) for data in result.renditions.values()))
                renditions = dict(zip(result.renditions, keys, strict=True))
                for name, file in result.rendition_files.items():
                    if Path(file).parent != Path(work):  # the sandbox's answer names only files it wrote there
                        raise InvalidFile("parse_failed", "The file couldn't be read (bad rendition).")
                    renditions[name] = (await storage.put_file(Path(file))).key
            meta = {
                **result.metadata,
                **({"renditions": renditions} if renditions else {}),
                **({"vision": vision} if vision else {}),
                **({"quota": taken} if taken else {}),  # kept so a later failure can still give it back
                "build": build,  # lets an identical later upload reuse this index (reuse.py)
            }

            owner = {"owner_id": v.owner_id, "workspace_id": v.workspace_id, "version_id": version_id}
            await write_blocks(db, owner, blocks)
            await set_state(
                db,
                version_id,
                "indexing",
                progress=index_from,
                stage_detail="Indexing",
                page_count=result.page_count,
                meta=meta,
            )

            async def indexed(share: float) -> None:
                await db.execute(
                    update(DocumentVersion)
                    .where(DocumentVersion.id == version_id)
                    .values(progress=index_from + (INDEX_END - index_from) * share)
                )
                await db.commit()

            await write_chunks(db, owner, blocks, check=check, on_batch=indexed)

            n_blocks = await db.scalar(select(func.count()).select_from(Block).where(Block.version_id == version_id))
            n_chunks = await db.scalar(select(func.count()).select_from(Chunk).where(Chunk.version_id == version_id))
            if not n_blocks or not n_chunks:
                raise InvalidFile("index_empty", "No readable text was found in this file.")
            await set_state(db, version_id, "ready", progress=1.0, stage_detail=None)
            if handler.name in gates.MEDIA and result.metadata.get("duration_ms"):
                await gates.media_used(db, owner_id, plan, taken, int(result.metadata["duration_ms"]))
            trace_metadata(pages=result.page_count, blocks=n_blocks, chunks=n_chunks)
        except InvalidFile as e:
            await db.rollback()
            message = e.message
            if e.code == "too_long" and minutes is not None and minutes < _format_minutes(handler.name):
                message = f"This recording is longer than the {minutes} minutes your plan has left."
            await set_state(db, version_id, "failed", error_code=e.code, error_detail=message, stage_detail=None)
            await _give_back(db, version_id, owner_id, taken)
            if e.code in REFUSED:
                await forget_blocked(db, version_id, e.code)
        except (Cancelled, asyncio.CancelledError) as e:
            # procrastinate aborts an async job by cancelling its task, so a cancel usually arrives as CancelledError.
            stopped.set()
            await db.rollback()
            await set_state(db, version_id, "cancelled", stage_detail=None)
            await _give_back(db, version_id, owner_id, taken)
            if isinstance(e, asyncio.CancelledError):
                raise
        except TransientError:
            await db.rollback()
            if not final_attempt:
                await set_state(db, version_id, "queued", stage_detail="Retrying")
                raise  # procrastinate retries with backoff
            log.warning("ingest_gave_up", extra={"version_id": str(version_id)})
            await set_state(
                db,
                version_id,
                "failed",
                error_code="unavailable",
                error_detail="The file couldn't be processed right now. Try again later.",
                stage_detail=None,
            )
            await _give_back(db, version_id, owner_id, taken)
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
            await _give_back(db, version_id, owner_id, taken)
