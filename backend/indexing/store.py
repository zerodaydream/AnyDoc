"""Write a version's IR blocks and their chunks (text, FTS, embeddings). Shared by ingestion and owner corrections."""

import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.models import Block, Chunk
from backend.document_ir.models import IRBlock
from backend.indexing.chunker import chunk_blocks
from backend.indexing.embeddings import get_embedder

EMBED_BATCH = 64


async def write_blocks(
    db: AsyncSession, owner: dict[str, uuid.UUID], blocks: list[IRBlock], *, commit: bool = True
) -> None:
    """Replace the version's blocks and drop its chunks (retry-safe: wipes an earlier attempt). With `commit`
    False the caller commits, so the swap is one transaction."""
    vid = owner["version_id"]
    await db.execute(delete(Chunk).where(Chunk.version_id == vid))
    await db.execute(delete(Block).where(Block.version_id == vid))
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
    await (db.commit() if commit else db.flush())


async def known_embeddings(db: AsyncSession, version_id: uuid.UUID) -> dict[str, list[float]]:
    """The version's chunk embeddings by chunk text, from the current embedding model, to reuse when re-indexing."""
    model = get_embedder().model_id
    rows = await db.execute(
        select(Chunk.text, Chunk.embedding).where(Chunk.version_id == version_id, Chunk.embedding_model == model)
    )
    return {t: list(e) for t, e in rows if e is not None}


async def write_chunks(
    db: AsyncSession,
    owner: dict[str, uuid.UUID],
    blocks: list[IRBlock],
    *,
    reuse: dict[str, list[float]] | None = None,
    check: Callable[[], None] = lambda: None,
    on_batch: Callable[[float], Awaitable[None]] | None = None,
    commit: bool = True,
) -> None:
    """Chunk and embed the blocks in batches, committing each. Chunks whose text is in `reuse` keep that embedding;
    `on_batch` gets the share done after each batch."""
    drafts = chunk_blocks(blocks)
    embedder = get_embedder()
    reuse = reuse or {}
    for i in range(0, len(drafts), EMBED_BATCH):
        check()
        batch = drafts[i : i + EMBED_BATCH]
        new = [d.text for d in batch if d.text not in reuse]
        fresh = dict(zip(new, await embedder.embed_documents(new), strict=True)) if new else {}
        db.add_all(
            Chunk(
                **owner,
                ordinal=i + j,
                block_ids=d.block_ids,
                text=d.text,
                embedding=reuse.get(d.text) or fresh[d.text],
                embedding_model=embedder.model_id,
            )
            for j, d in enumerate(batch)
        )
        await (db.commit() if commit else db.flush())
        if on_batch:
            await on_batch(min(1.0, (i + len(batch)) / len(drafts)))
