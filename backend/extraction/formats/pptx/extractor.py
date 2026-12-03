"""PPTX -> IR blocks with slide locations, plus the LibreOffice render and a deck file for the viewer (ADR-0012).

Runs inside the parsing sandbox: no DB, no network. Every block's text comes from the OOXML; the render only adds
word boxes (align.py). Without a render the document is still complete; the viewer draws slides from deck.json.
"""

import gzip
import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits, ExtractResult, IRBlock
from backend.extraction.formats.pptx.align import PageGlyphs, char_boxes, read_pages, word_boxes
from backend.extraction.formats.pptx.deck import Deck, Shape, Slide, bounds, read_deck
from backend.extraction.formats.pptx.locate import locate_pptx
from backend.extraction.formats.pptx.render import render_pdf
from backend.extraction.ooxml import media_pictures
from backend.extraction.tabular.blocks import profile, table_blocks
from backend.extraction.tabular.table import Table, column_names, make_table

PDF_RENDITION = "slides.pdf"
DECK_RENDITION = "deck.json"


def slide_label(slide: Slide) -> str:
    """How a slide is named in section paths: "Slide 7: Pricing (hidden)"."""
    label = f"Slide {slide.index}" + (f": {slide.title}" if slide.title else "")
    return label + (" (hidden)" if slide.hidden else "")


def section_of(slide: Slide) -> list[str]:
    return [s for s in (slide.section, slide_label(slide)) if s]


def table_name(slide: Slide, shape: Shape, n: int) -> str:
    """The name a query uses for a slide table or chart: "slide 3 table 1", "slide 4 chart 1"."""
    return f"slide {slide.index} {'chart' if shape.kind == 'chart' else 'table'} {n}"


def shape_table(shape: Shape) -> Table:
    """A table shape's rows (header found as in CSV), or a chart's data (its first row is always the header)."""
    if shape.kind == "chart":
        return Table(shape.rows, 0, column_names(shape.rows, 0))
    return make_table(shape.rows)


def deck_tables(deck: Deck) -> list[tuple[str, Slide, Shape]]:
    out: list[tuple[str, Slide, Shape]] = []
    for slide in deck.slides:
        counts = {"table": 0, "chart": 0}
        for shape in slide.shapes:
            if shape.kind in counts and len(shape.rows) >= 2:
                counts[shape.kind] += 1
                out.append((table_name(slide, shape, counts[shape.kind]), slide, shape))
    return out


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()[:8]


class _Builder:
    def __init__(self, deck: Deck, pages: list[PageGlyphs] | None) -> None:
        self.deck, self.pages = deck, pages
        self.blocks: list[IRBlock] = []
        self.unmatched: set[int] = set()  # slides with text the render didn't show
        self.footers: set[str] = set()

    def add(self, slide: Slide, kind: str, content: str, meta: dict[str, Any], heading: bool = False) -> None:
        meta = {"slide": slide.index, "hidden": slide.hidden, **meta}
        n = len(self.blocks)
        self.blocks.append(
            IRBlock(
                block_id=f"pptx:{slide.index}:{n}:{_digest(content)}",
                ordinal=n,
                type="heading" if heading else "paragraph",
                content=content,
                page=slide.index,
                source_location=locate_pptx(content, slide.index, meta, 0, len(content)),
                format_metadata=meta,
                section_path=section_of(slide),
            )
        )

    def shape_meta(self, shape: Shape, part: str = "slide") -> dict[str, Any]:
        return {"part": part, "shape": shape.id, "shape_name": shape.name, "box": list(shape.box)}

    def text_shape(self, slide: Slide, shape: Shape) -> None:
        content = "\n".join(shape.paras)
        if shape.placeholder == "ftr":  # the same footer on every slide is indexed once
            if content in self.footers:
                return
            self.footers.add(content)
        meta = self.shape_meta(shape)
        if shape.links:
            meta["links"] = shape.links
        page = self.pages[slide.index - 1] if self.pages else None
        if page is not None:
            boxes: dict[int, Any] = {}
            at = 0
            for para in shape.paras:
                boxes.update({at + i: b for i, b in char_boxes(page, para, bounds(shape)).items()})
                at += len(para) + 1
            meta["words"] = word_boxes(content, boxes)
            # SmartArt is drawn from a cached drawing some files lack: not finding it there isn't a render problem.
            if shape.kind != "smartart" and sum(1 for ch in content if not ch.isspace()) > len(boxes):
                self.unmatched.add(slide.index)
        self.add(slide, shape.kind, content, meta, heading=shape.kind == "title")

    def table_shape(self, slide: Slide, shape: Shape, name: str) -> None:
        table = shape_table(shape)
        part = "chart" if shape.kind == "chart" else "slide"
        meta: dict[str, Any] = {
            "slide": slide.index,
            "hidden": slide.hidden,
            "table": name,
            **self.shape_meta(shape, part),
        }
        page = self.pages[slide.index - 1] if self.pages else None
        if page is not None and shape.kind == "table":
            cell_boxes: dict[str, list[float]] = {}
            for r, row in enumerate(shape.rows, start=1):
                for c, text in enumerate(row):
                    got = list(char_boxes(page, text, bounds(shape)).values())
                    if got:
                        cell_boxes[f"{r}:{c}"] = [
                            min(b[0] for b in got),
                            min(b[1] for b in got),
                            max(b[2] for b in got),
                            max(b[3] for b in got),
                        ]
            meta["cell_boxes"] = cell_boxes
        if shape.kind == "chart" and shape.title:
            self.add(slide, "chart", f"Chart: {shape.title}", self.shape_meta(shape, "chart"))
        self.blocks += table_blocks(
            table,
            f"pptx:{slide.index}:t{shape.id}",
            locate_pptx,
            meta,
            first_ordinal=len(self.blocks),
            section=[*section_of(slide), name],
        )

    def slide(self, slide: Slide, names: dict[tuple[int, int], str]) -> None:
        for shape in slide.shapes:
            if shape.kind in ("text", "title", "smartart"):
                self.text_shape(slide, shape)
            elif shape.kind in ("table", "chart") and (slide.index, shape.id) in names:
                self.table_shape(slide, shape, names[(slide.index, shape.id)])
            elif shape.kind == "chart" and shape.title:
                self.add(slide, "chart", f"Chart: {shape.title}", self.shape_meta(shape, "chart"))
            elif shape.kind == "picture":
                self.add(slide, "picture", f"Picture: {shape.alt}", self.shape_meta(shape))
        if slide.notes.strip():
            self.add(slide, "notes", slide.notes, {"part": "notes"})
        for k, cm in enumerate(slide.comments):
            head = f"Comment by {cm.author}: " if cm.author else "Comment: "
            self.add(slide, "comment", head + cm.text, {"part": "comment", "comment": k, "text_start": len(head)})


def _viewer_deck(deck: Deck, rendered: bool, unmatched: set[int], names: dict[tuple[int, int], str]) -> bytes:
    """deck.json: what the viewer shows beside the render (notes, comments, chart data, outline) and the fallback."""
    slides = []
    for s in deck.slides:
        shapes = []
        for sh in s.shapes:
            d = asdict(sh)
            if (s.index, sh.id) in names:
                d["table_name"] = names[(s.index, sh.id)]
            shapes.append(d)
        slides.append(
            {
                "index": s.index,
                "hidden": s.hidden,
                "section": s.section,
                "title": s.title,
                "notes": s.notes,
                "comments": [asdict(c) for c in s.comments],
                "shapes": shapes,
                "unmatched": s.index in unmatched,
            }
        )
    body = {"width": deck.width, "height": deck.height, "rendered": rendered, "slides": slides}
    return gzip.compress(json.dumps(body, ensure_ascii=False).encode(), mtime=0)


def extract_pptx(path: Path, limits: ExtractLimits) -> ExtractResult:
    deck = read_deck(path, limits.max_pages)
    if not deck.slides:
        raise InvalidFile("no_slides", "This presentation has no slides.")
    chars = sum(
        len(p) for s in deck.slides for sh in s.shapes for p in [*sh.paras, *(c for r in sh.rows for c in r)]
    ) + sum(len(s.notes) for s in deck.slides)
    if chars > limits.max_chars:
        raise InvalidFile("too_long", f"This presentation has more than {limits.max_chars:,} characters of text.")

    rendered = render_pdf(path)
    pages: list[PageGlyphs] | None = None
    reason = rendered.reason
    if rendered.pdf is not None:
        try:
            pages = read_pages(rendered.pdf, deck.width, deck.height)
        except Exception:  # noqa: BLE001 - a broken render is a missing render, never a failed document
            pages, reason = None, "render_unreadable"
        if pages is not None and len(pages) != len(deck.slides):
            pages, reason = None, "render_page_mismatch"

    tables = deck_tables(deck)
    names = {(s.index, sh.id): name for name, s, sh in tables}
    builder = _Builder(deck, pages)
    for slide in deck.slides:
        builder.slide(slide, names)
    if not builder.blocks:
        if pictures := media_pictures(path):  # screened before the pipeline finds nothing to index
            return ExtractResult(page_count=len(deck.slides), blocks=[], pictures=pictures)
        raise InvalidFile("no_text", "This presentation has no text to read (pictures without descriptions only).")

    renditions = {DECK_RENDITION: _viewer_deck(deck, pages is not None, builder.unmatched, names)}
    if pages is not None and rendered.pdf is not None:
        renditions[PDF_RENDITION] = rendered.pdf
    tables_meta = []
    for name, _slide, shape in tables:
        table = shape_table(shape)
        tables_meta.append(
            {
                "path": name,
                "kind": shape.kind,
                "title": shape.title,
                "data_rows": len(table.data_rows()),
                "column_count": len(table.columns),
                "columns": profile(table),
            }
        )
    words = sum(len(b.content.split()) for b in builder.blocks)
    return ExtractResult(
        page_count=len(deck.slides),
        blocks=builder.blocks,
        pictures=media_pictures(path),
        metadata={
            "title": deck.title,
            "slides": len(deck.slides),
            "hidden_slides": [s.index for s in deck.slides if s.hidden],
            "slide_size": [deck.width, deck.height],
            "rendered": pages is not None,
            "render_reason": reason,
            "renderer": rendered.engine,
            "unmatched_slides": sorted(builder.unmatched),
            "tables": tables_meta,
            "word_count": words,
        },
        renditions=renditions,
    )
