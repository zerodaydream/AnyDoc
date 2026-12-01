"""OcrPage -> IR blocks + vision tasks. Formats supply only how a pixel box becomes their rect and location."""

import hashlib
import io
from collections.abc import Callable

from PIL import Image

from backend.document_ir.models import IRBlock, Rect, SourceLocation, VisionTask
from backend.ocr.types import Box, OcrPage

# A page with less recognised text than this is described whole by the vision model (photos, charts, diagrams).
# Pictures inside text pages are described as figure regions instead, so text-only scans cost no vision calls.
DESCRIBE_MAX_CHARS = 80
MAX_REGIONS = 6  # unread regions sent for reading, per page, largest first
MAX_FIGURES = 4  # pictures inside a page sent for description, largest first
MIN_REGION_SHARE = 0.0005  # smaller unread specks are noise
DESCRIBE_SIDE = 1600  # longest side of a page image sent for description
CONTEXT_CHARS = 1500

ToRect = Callable[[Box], Rect]
ToLocation = Callable[[list[Rect]], SourceLocation]


def page_blocks(
    page: OcrPage,
    img: Image.Image,
    *,
    page_no: int,
    prefix: str,
    ordinal: int,
    to_rect: ToRect,
    to_location: ToLocation,
    section: list[str],
    describe_below: int = DESCRIBE_MAX_CHARS,
) -> tuple[list[IRBlock], list[VisionTask], list[str]]:
    """Blocks in reading order (vision placeholders included, empty), their tasks, and the section path after. A page
    with fewer recognised chars than `describe_below` is described whole."""
    texts: list[tuple[float, IRBlock]] = []
    for i, p in enumerate(page.paragraphs):
        content, spans = p.spans()
        digest = hashlib.sha1(content.encode(), usedforsecurity=False).hexdigest()[:8]
        if p.heading:
            section = [content[:200]]
        b = IRBlock(
            block_id=f"{prefix}:{page_no}:{i}:{digest}",
            ordinal=0,
            type="heading" if p.heading else "paragraph",
            content=content,
            page=page_no,
            source_location=to_location([to_rect(ln.box) for ln in p.lines]),
            format_metadata={
                "words": [[s, e, *to_rect(w.box)] for s, e, w in spans],
                "word_conf": [round(w.conf, 3) for _, _, w in spans],
                "ocr": True,
            },
            confidence=round(p.conf, 3),
            section_path=list(section),
        )
        texts.append((p.box[1], b))

    tasks: list[VisionTask] = []
    area = page.width * page.height
    regions = [r for r in page.unread if _area(r) >= MIN_REGION_SHARE * area]
    for j, r in enumerate(sorted(regions, key=_area, reverse=True)[:MAX_REGIONS]):
        block = _placeholder(f"{prefix}:{page_no}:ink{j}", "handwriting", page_no, to_rect(r), to_location, section)
        tasks.append(VisionTask(task="read", block=block, image=_crop(img, r), context=_near(page, r)))
        texts.append((r[1], block))
    whole_page = not page.blank and page.text_chars < describe_below
    if not whole_page:
        for j, r in enumerate(sorted(page.figures, key=_area, reverse=True)[:MAX_FIGURES]):
            block = _placeholder(f"{prefix}:{page_no}:fig{j}", "figure", page_no, to_rect(r), to_location, section)
            tasks.append(VisionTask(task="describe", block=block, image=_crop(img, r), context=_near(page, r)))
            texts.append((r[1], block))
    ordered = [b for _, b in sorted(texts, key=lambda t: t[0])] if tasks else [b for _, b in texts]

    if whole_page:
        whole: Box = (0, 0, page.width, page.height)
        block = _placeholder(f"{prefix}:{page_no}:pic", "figure", page_no, to_rect(whole), to_location, section)
        text = " ".join(p.spans()[0] for p in page.paragraphs)[:CONTEXT_CHARS]
        tasks.append(VisionTask(task="describe", block=block, image=_jpeg(img, DESCRIBE_SIDE), context=text))
        ordered.append(block)

    for k, b in enumerate(ordered):
        b.ordinal = ordinal + k
    return ordered, tasks, section


def _placeholder(
    block_id: str, kind: str, page_no: int, rect: Rect, to_location: ToLocation, section: list[str]
) -> IRBlock:
    """An empty block over the region; `rect` lets the vision step give its reading one word box (any format)."""
    return IRBlock(
        block_id=block_id,
        ordinal=0,
        type="figure" if kind == "figure" else "handwriting",
        content="",
        page=page_no,
        source_location=to_location([rect]),
        format_metadata={"origin": "vision", "rect": rect},
        section_path=list(section),
    )


def _area(r: Box) -> float:
    return (r[2] - r[0]) * (r[3] - r[1])


def _crop(img: Image.Image, r: Box) -> bytes:
    """The region with a margin of half its height (at least 12 px), so the model sees the strokes' surroundings."""
    m = max(12.0, (r[3] - r[1]) / 2)
    box = (max(0, r[0] - m), max(0, r[1] - m), min(img.width, r[2] + m), min(img.height, r[3] + m))
    return _jpeg(img.crop(box), DESCRIBE_SIDE)


def _jpeg(img: Image.Image, side: int) -> bytes:
    im = img.convert("RGB")
    im.thumbnail((side, side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def _near(page: OcrPage, r: Box) -> str:
    """Text of paragraphs within three region heights of it (labels like "Signature:" or "Date:")."""
    reach = 3 * (r[3] - r[1])
    near = [p for p in page.paragraphs if _distance(p.box, r) <= reach]
    return " / ".join(p.spans()[0] for p in near)[:300]


def _distance(a: Box, b: Box) -> float:
    dx = max(0.0, b[0] - a[2], a[0] - b[2])
    dy = max(0.0, b[1] - a[3], a[1] - b[3])
    return max(dx, dy)
