"""Asking about a region the reader selected in the viewer (Pro). The selection is untrusted reader input: its text
picks the blocks it covers, and a picture of it is read by the vision model only when it holds no text."""

import base64
import binascii
import uuid
from typing import Any

from pydantic import BaseModel, Field, TypeAdapter, field_validator
from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.models import Block, Chunk
from backend.document_ir.models import SourceLocation
from backend.grounding.normalize import normalize
from backend.retrieval.retriever import lexical_chunk_ids
from backend.security.auth import Principal

MAX_TEXT = 4000  # characters of selected text sent with a question
MAX_IMAGE = 2 * 2**20  # bytes of the selected region's picture
MIN_TEXT = 40  # a selection with less matched text than this is read by the vision model, when it has a picture
MAX_BLOCKS = 40  # selected blocks shown to the model first
_CANDIDATES = 60  # chunks searched for the selected text
_WINDOW = 24  # characters of the selection that must appear in a block for it to count as selected
_IMAGE_MAGIC = (b"\xff\xd8\xff",)  # JPEG only: the client encodes the crop
_location = TypeAdapter(SourceLocation)


class SelectionIn(BaseModel):
    """What the reader selected: its text (if any), a JPEG of a drawn area (if any), and where that area is."""

    text: str = Field(default="", max_length=MAX_TEXT)
    image: str | None = None  # base64 JPEG of a drawn area
    location: dict[str, Any] | None = None  # the drawn area, in the format's own SourceLocation
    label: str = Field(default="", max_length=80)  # "page 3", shown on the question

    @field_validator("location")
    @classmethod
    def _valid_location(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return None if v is None else _location.validate_python(v).model_dump()

    @field_validator("image")
    @classmethod
    def _valid_image(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if len(v) > MAX_IMAGE * 4 // 3 + 4:
            raise ValueError("The selected area is too large.")
        try:
            raw = base64.b64decode(v, validate=True)
        except (binascii.Error, ValueError) as e:
            raise ValueError("The selected area could not be read.") from e
        if not raw.startswith(_IMAGE_MAGIC):
            raise ValueError("The selected area could not be read.")
        return v

    def image_bytes(self) -> bytes | None:
        return base64.b64decode(self.image) if self.image else None

    def public(self) -> dict[str, Any]:
        """Stored on the question and shown with it: never the picture."""
        return {"label": self.label, "text": " ".join(self.text.split())[:300], "area": self.location is not None}


def _windows(sel: str) -> list[str]:
    """Overlapping cuts of the normalised selection, ending with its last characters: a selection that starts or
    ends partway into a block still shares a whole cut with it."""
    cuts = [sel[i : i + _WINDOW] for i in range(0, len(sel) - _WINDOW + 1, _WINDOW // 2)]
    return [*cuts, sel[-_WINDOW:]]


def covers(selection: str, content: str) -> bool:
    """Whether a block's text is part of what the reader selected (whitespace, case and quotes don't matter)."""
    sel, _ = normalize(selection)
    body, _ = normalize(content)
    if not sel or not body:
        return False
    if sel in body or (len(body) >= 3 and body in sel):
        return True
    if len(sel) < _WINDOW:
        return False
    if any(w in body for w in _windows(sel)):
        return True
    return len(sel) <= 400 and fuzz.partial_ratio(sel, body) >= 92  # small text-layer drift (ligatures, hyphens)


async def selected_blocks(db: AsyncSession, principal: Principal, version_id: uuid.UUID, text: str) -> list[Block]:
    """This version's blocks that the selected text covers, in document order. Owner-scoped."""
    if not text.strip():
        return []
    ids = await lexical_chunk_ids(db, principal, version_id, text[:2000], _CANDIDATES)
    if not ids:
        return []
    block_ids = {
        bid
        for c in (
            await db.scalars(
                select(Chunk.block_ids).where(
                    Chunk.id.in_(ids),
                    Chunk.owner_id == principal.owner_id,
                    Chunk.workspace_id == principal.workspace_id,
                )
            )
        ).all()
        for bid in c
    }
    rows = (
        await db.scalars(
            select(Block)
            .where(
                Block.version_id == version_id,
                Block.owner_id == principal.owner_id,
                Block.workspace_id == principal.workspace_id,
                Block.block_id.in_(block_ids),
            )
            .order_by(Block.ordinal)
        )
    ).all()
    return [b for b in rows if covers(text, b.content)][:MAX_BLOCKS]


def area_block(location: dict[str, Any], reading: str) -> Block:
    """A transient block holding the vision model's reading of a drawn area; it cites the area itself."""
    first = (location.get("regions") or [{}])[0]
    page = first.get("page") or first.get("slide")
    return Block(
        block_id=f"selection:{uuid.uuid4().hex[:8]}",
        ordinal=-1,
        page=page if isinstance(page, int) else None,
        type="figure",
        content=reading,
        source_location=location,
        format_metadata={"origin": "vision", "fixed_location": location},
        confidence=None,
        section_path=["Your selection"],
        token_estimate=len(reading) // 4 + 1,
    )
