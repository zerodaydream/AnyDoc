"""Map a verified char span of a PPTX block to slide rects, notes/comment offsets or table cells, from the IR only."""

from typing import Any

from backend.document_ir.models import PptxLocation, PptxRegion
from backend.extraction.tabular.locate import cells, label_cells


def _line_rects(words: list[list[float]], start: int, end: int) -> list[list[float]]:
    """Word boxes under content[start:end], merged per line (vertical overlap above half the shorter height)."""
    rects: list[list[float]] = []
    for w_start, w_end, x0, y0, x1, y1 in words:
        if w_end <= start or w_start >= end:
            continue
        last = rects[-1] if rects else None
        if last and min(last[3], y1) - max(last[1], y0) > 0.5 * min(last[3] - last[1], y1 - y0) and x0 >= last[0]:
            last[0], last[1], last[2], last[3] = min(last[0], x0), min(last[1], y0), max(last[2], x1), max(last[3], y1)
        else:
            rects.append([x0, y0, x1, y1])
    return rects


def locate_pptx(content: str, page: int | None, format_metadata: dict[str, Any], start: int, end: int) -> PptxLocation:
    m = format_metadata
    base: dict[str, Any] = {
        "slide": m["slide"],
        "part": m.get("part", "slide"),
        "shape": m.get("shape"),
        "shape_name": m.get("shape_name", ""),
        "box": m.get("box"),
    }
    if "segments" in m:  # a slide table or chart, or a computed result over one
        found = cells(content, m, start, end)
        boxes: dict[str, list[float]] = m.get("cell_boxes") or {}
        rects = [
            boxes[f"{r}:{c}"]
            for reg in found["regions"]
            for r in range(reg.row_start, reg.row_end + 1)
            for c in range(reg.col_start, reg.col_end + 1)
            if f"{r}:{c}" in boxes
        ]
        return PptxLocation(regions=[PptxRegion(**base, cells=found["regions"], rects=rects)])
    if base["part"] in ("notes", "comment"):
        offset = int(m.get("text_start", 0))
        a, b = max(0, start - offset), max(0, end - offset)
        return PptxLocation(regions=[PptxRegion(**base, char_start=a, char_end=max(a, b), comment=m.get("comment"))])
    return PptxLocation(regions=[PptxRegion(**base, rects=_line_rects(m.get("words") or [], start, end))])


def label_pptx(location: dict[str, Any]) -> str:
    """ "slide 7", "slide 7 notes", "slide 7 comment", "slide 4 chart, row 5"."""
    region = location["regions"][0]
    head = f"slide {region['slide']}"
    part = region.get("part", "slide")
    if part in ("notes", "comment"):
        return f"{head} {part}"
    if region.get("cells"):
        kind = "chart" if part == "chart" else "table"
        rows = len({r for c in region["cells"] for r in range(c["row_start"], c["row_end"] + 1)})
        return f"{head} {kind}, {label_cells({'regions': region['cells'], 'rows': rows, 'columns': []})}"
    return head
