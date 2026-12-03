"""Match a shape's OOXML text to PDFium glyphs on its rendered page, giving per-character boxes (ADR-0012).

Whitespace is ignored on both sides and NFKC applied per character, so ligatures and spacing never break a match.
Among all occurrences, the one with most glyphs inside the shape's frame wins; each glyph is used once per page.
A paragraph that isn't found is retried word by word, so partly rendered text still gets partial boxes.
"""

import re
import unicodedata
from dataclasses import dataclass, field

import pypdfium2 as pdfium

from backend.extraction.pdfium_text import char_at

Box = tuple[float, float, float, float]  # x0, y0, x1, y1 slide points, origin top-left

TOLERANCE = 6.0  # points a glyph centre may sit outside the frame (auto-fit, insets, italics)
MIN_WORD = 3  # word-by-word retry skips shorter words: too likely to match somewhere else


@dataclass(slots=True)
class PageGlyphs:
    text: str  # NFKC of every non-space glyph, concatenated
    owner: list[int]  # text index -> glyph index
    boxes: list[Box]  # glyph index -> box
    used: set[int] = field(default_factory=set)


def read_pages(pdf: bytes, width: float, height: float) -> list[PageGlyphs]:
    """Every page's glyphs in slide points (PDF user space flipped to top-left, scaled to the slide size)."""
    doc = pdfium.PdfDocument(pdf)
    try:
        pages: list[PageGlyphs] = []
        for i in range(len(doc)):
            page = doc[i]
            pw, ph = page.get_size()
            sx, sy = width / pw if pw else 1.0, height / ph if ph else 1.0
            tp = page.get_textpage()
            try:
                text: list[str] = []
                owner: list[int] = []
                boxes: list[Box] = []
                count = tp.count_chars()
                for k in range(count):
                    ch = unicodedata.normalize("NFKC", char_at(tp.raw, k, count) or "")
                    if not ch or ch.isspace():
                        continue
                    l, b, r, t = tp.get_charbox(k)
                    g = len(boxes)
                    boxes.append((round(l * sx, 2), round((ph - t) * sy, 2), round(r * sx, 2), round((ph - b) * sy, 2)))
                    for c in ch:
                        if not c.isspace():
                            text.append(c)
                            owner.append(g)
                pages.append(PageGlyphs("".join(text), owner, boxes))
            finally:
                tp.close()
                page.close()
        return pages
    finally:
        doc.close()


def _key(text: str, start: int = 0) -> tuple[str, list[int]]:
    """NFKC of the non-space chars of `text`, and each key char's index in `text` (+ start)."""
    out: list[str] = []
    where: list[int] = []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch):
            if not c.isspace():
                out.append(c)
                where.append(start + i)
    return "".join(out), where


def _inside(box: Box, frame: Box) -> bool:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return frame[0] - TOLERANCE <= cx <= frame[2] + TOLERANCE and frame[1] - TOLERANCE <= cy <= frame[3] + TOLERANCE


def _find(page: PageGlyphs, key: str, frame: Box) -> list[int] | None:
    """Glyph indexes of the best unused occurrence of `key` with at least one glyph in the frame."""
    best: tuple[int, list[int]] | None = None
    at = page.text.find(key)
    while at != -1:
        glyphs = page.owner[at : at + len(key)]
        if not page.used.intersection(glyphs):
            score = sum(1 for g in set(glyphs) if _inside(page.boxes[g], frame))
            if score and (best is None or score > best[0]):
                best = (score, glyphs)
        at = page.text.find(key, at + 1)
    return best[1] if best else None


def char_boxes(page: PageGlyphs, text: str, frame: Box) -> dict[int, Box]:
    """Box of each char of `text` (one paragraph or cell) found on the page; whitespace and unmatched chars absent."""
    out: dict[int, Box] = {}
    key, where = _key(text)
    if not key:
        return out
    glyphs = _find(page, key, frame)
    if glyphs is not None:
        page.used.update(glyphs)
        for i, g in zip(where, glyphs, strict=True):
            out.setdefault(i, page.boxes[g])
        return out
    for m in re.finditer(r"\S+", text):  # partly rendered (a missing font, cut-off text): word by word
        wkey, wwhere = _key(m.group(), m.start())
        if len(wkey) < MIN_WORD:
            continue
        found = _find(page, wkey, frame)
        if found is not None:
            page.used.update(found)
            for i, g in zip(wwhere, found, strict=True):
                out.setdefault(i, page.boxes[g])
    return out


def word_boxes(content: str, boxes: dict[int, Box]) -> list[list[float]]:
    """[start, end, x0, y0, x1, y1] per whitespace-separated word of `content` with at least one char box."""
    out: list[list[float]] = []
    for m in re.finditer(r"\S+", content):
        got = [boxes[i] for i in range(m.start(), m.end()) if i in boxes]
        if got:
            out.append(
                [
                    m.start(),
                    m.end(),
                    min(b[0] for b in got),
                    min(b[1] for b in got),
                    max(b[2] for b in got),
                    max(b[3] for b in got),
                ]
            )
    return out
