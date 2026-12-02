"""Reading order and paragraphs for OCR lines: horizontal-first XY-cut, then gap-based paragraph grouping."""

import statistics

from backend.ocr.types import OcrLine, OcrParagraph

ROW_GAP = 1.0  # blank space (in median line heights) that separates bands, and paragraphs inside a band
COLUMN_GAP = 1.5  # blank space between columns, in median line heights
HEADING_SIZE = 1.35  # a one-line paragraph this many times taller than body lines is a heading
HEADING_WORDS = 12


def paragraphs(lines: list[OcrLine]) -> list[OcrParagraph]:
    """Lines (upright frame) -> paragraphs in reading order. Bands split by full-width gaps, then columns."""
    if not lines:
        return []
    h = statistics.median(ln.height for ln in lines)
    out: list[OcrParagraph] = []
    for leaf in _xy_cut(lines, h):
        out += _group(sorted(leaf, key=lambda ln: (ln.box[1], ln.box[0])), h)
    for p in out:
        words = sum(len(ln.words) for ln in p.lines)
        if len(p.lines) != 1 or words > HEADING_WORDS:
            continue
        # Body height from the other lines: on a short page (a slide) the heading itself would lift the median.
        body = [ln.height for ln in lines if ln is not p.lines[0]]
        p.heading = bool(body) and p.lines[0].height >= HEADING_SIZE * statistics.median(body)
    return out


def _xy_cut(lines: list[OcrLine], h: float) -> list[list[OcrLine]]:
    rows = _split(lines, axis=1, gap=ROW_GAP * h)
    if len(rows) > 1:
        return [leaf for r in rows for leaf in _xy_cut(r, h)]
    cols = _split(lines, axis=0, gap=COLUMN_GAP * h)
    if len(cols) > 1:
        return [leaf for c in cols for leaf in _xy_cut(c, h)]
    return [lines]


def _split(lines: list[OcrLine], axis: int, gap: float) -> list[list[OcrLine]]:
    """Cut where no line covers a stretch of at least `gap` along the axis (0 = x, 1 = y)."""
    ordered = sorted(lines, key=lambda ln: ln.box[axis])
    groups: list[list[OcrLine]] = [[ordered[0]]]
    reach = ordered[0].box[axis + 2]
    for ln in ordered[1:]:
        if ln.box[axis] - reach >= gap:
            groups.append([])
        groups[-1].append(ln)
        reach = max(reach, ln.box[axis + 2])
    return groups


def _group(lines: list[OcrLine], h: float) -> list[OcrParagraph]:
    out: list[OcrParagraph] = []
    for ln in lines:
        prev = out[-1].lines[-1] if out else None
        if prev is not None and _continues(prev, ln, h):
            out[-1].lines.append(ln)
        else:
            out.append(OcrParagraph([ln]))
    return out


def _continues(prev: OcrLine, cur: OcrLine, h: float) -> bool:
    gap = cur.box[1] - prev.box[3]
    similar = 0.7 <= cur.height / prev.height <= 1 / 0.7
    overlaps = min(prev.box[2], cur.box[2]) > max(prev.box[0], cur.box[0])
    return -0.3 * h <= gap < ROW_GAP * h and similar and overlaps
