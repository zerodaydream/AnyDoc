"""Local OCR with RapidOCR (PP-OCRv6 small, ONNX, CPU): image -> paragraphs with word boxes (ADR-0013, evidence D19).

Detection finds lines; we recognise each line ourselves so wide lines can be split at word gaps first (the
recogniser garbles lines wider than ~12x their height: CER 3.4% -> 0.04% in the spike). Runs in the sandbox.
"""

import functools
import math
import statistics
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from backend.ocr.layout import paragraphs
from backend.ocr.types import Box, OcrLine, OcrPage, OcrWord, union

MAX_SIDE = 3000  # detector input; the spike measured fewer bad lines at 3000 than the default 2000
SPLIT_RATIO = 12.0  # split line crops wider than this many heights at their widest blank gap
REC_SHAPE_RATIO = 320 / 48  # recogniser input is padded to at least this width/height
READ_MIN = 0.6  # a line scored below this is not trusted as text; it goes to `unread` (handwriting, signatures)
ORIENT_SAMPLE = 8  # largest lines recognised per candidate rotation
BLANK_STD = 4.0  # grey-level spread below which a page is one flat colour
FIGURE_SHARE = 0.04  # stray ink covering more of the page than this is a picture (described), not a mark (read)
FIGURE_LINES = 3  # ...and at least this many lines tall: a signature is wide but short, a picture is not

Array = NDArray[np.uint8]


@functools.cache
def _engine() -> Any:
    from rapidocr import RapidOCR

    # Models ship inside the rapidocr wheel; nothing is downloaded. Flags are passed on every call because RapidOCR
    # keeps the last call's use_det/use_cls/use_rec.
    return RapidOCR(params={"Global.log_level": "error", "Global.max_side_len": MAX_SIDE})


def read_image(img: Image.Image) -> OcrPage:
    """OCR one upright-or-rotated page. Boxes in the result are in `img`'s own pixel frame."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    arr = np.asarray(rgb)
    boxes = _detect(arr)
    rotation = _orientation(arr, boxes)
    if rotation:
        arr = np.asarray(rgb.rotate(rotation, expand=True))  # PIL turns counter-clockwise: content becomes upright
        boxes = _detect(arr)
    lines, unread = _recognise(arr, boxes)
    line_h = statistics.median(ln.height for ln in lines) if lines else 24.0
    gray = np.asarray(Image.fromarray(arr).convert("L"))
    page = OcrPage(
        width=w, height=h, rotation=rotation, paragraphs=paragraphs(lines), blank=float(gray.std()) < BLANK_STD
    )
    blobs = _stray_ink(gray, boxes, line_h)
    area = arr.shape[0] * arr.shape[1]
    page.figures = [
        b for b in blobs if (b[2] - b[0]) * (b[3] - b[1]) > FIGURE_SHARE * area and b[3] - b[1] >= FIGURE_LINES * line_h
    ]
    page.unread = _merge(unread + [b for b in blobs if b not in page.figures], line_h)
    if rotation:
        _unrotate(page, rotation, arr.shape[1], arr.shape[0])
    return page


def _detect(arr: Array) -> list[Box]:
    det = _engine()(arr, use_det=True, use_cls=False, use_rec=False)
    if det.boxes is None:
        return []
    out = [(float(q[:, 0].min()), float(q[:, 1].min()), float(q[:, 0].max()), float(q[:, 1].max())) for q in det.boxes]
    return [b for b in out if b[2] - b[0] >= 4 and b[3] - b[1] >= 4]


def _orientation(arr: Array, boxes: list[Box]) -> int:
    """0/90/180/270: pick the turn whose sample lines the recogniser reads with the highest mean score."""
    if not boxes:
        return 0
    tall = sum(b[3] - b[1] > 1.5 * (b[2] - b[0]) for b in boxes)
    candidates = (90, 270) if tall > len(boxes) / 2 else (0, 180)
    sample = sorted(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)[:ORIENT_SAMPLE]
    img = Image.fromarray(arr)

    def score(turn: int) -> float:
        scores = []
        for b in sample:
            crop = img.crop(b).rotate(turn, expand=True)
            r = _rec(np.asarray(crop))
            scores.append(float(r.scores[0]) if r.txts and r.txts[0] else 0.0)
        return sum(scores) / len(scores)

    return max(candidates, key=score)


def _rec(crop: Array) -> Any:
    return _engine()(np.ascontiguousarray(crop), use_det=False, use_cls=False, use_rec=True, return_word_box=True)


def _recognise(arr: Array, boxes: list[Box]) -> tuple[list[OcrLine], list[Box]]:
    gray = np.asarray(Image.fromarray(arr).convert("L"))
    lines: list[OcrLine] = []
    unread: list[Box] = []
    for b in boxes:
        x0, y0, x1, y1 = int(b[0]), int(b[1]), math.ceil(b[2]), math.ceil(b[3])
        crop = arr[y0:y1, x0:x1]
        words: list[OcrWord] = []
        scores: list[float] = []
        for a, z in _spans(gray[y0:y1, x0:x1], int(SPLIT_RATIO * (y1 - y0))):
            r = _rec(crop[:, a:z])
            text = (r.txts or ("",))[0].strip()
            if not text:
                continue
            scores.append(float(r.scores[0]))
            info = r.word_results[0] if r.word_results else None
            words += _words(text, info, z - a, y1 - y0, offset=(x0 + a, y0))
        score = sum(scores) / len(scores) if scores else 0.0
        if not words or score < READ_MIN:
            unread.append(b)
            continue
        lines.append(OcrLine(words=words, box=b, conf=score))
    return lines, unread


def _spans(gray: Array, max_w: int) -> list[tuple[int, int]]:
    """Cut a line crop into pieces at most max_w wide, at the widest blank column run in each piece's last half."""
    w = gray.shape[1]
    if max_w <= 0 or w <= max_w:
        return [(0, w)]
    ink = (gray < 128).any(axis=0)
    out: list[tuple[int, int]] = []
    start = 0
    while w - start > max_w:
        lo, hi = start + max_w // 2, start + max_w
        cut, best, run = hi, 0, 0
        for x in range(lo, hi):
            run = 0 if ink[x] else run + 1
            if run and run >= best:
                cut, best = x - run // 2, run
        out.append((start, cut))
        start = cut
    out.append((start, w))
    return out


def _words(text: str, info: Any, w: int, h: int, offset: tuple[int, int]) -> list[OcrWord]:
    """Word boxes from the recogniser's per-character columns (CTC output steps across the padded input)."""
    tokens = text.split()
    ox, oy = offset
    cols: list[list[int]] = list(getattr(info, "word_cols", None) or [])
    chars: list[list[str]] = list(getattr(info, "words", None) or [])
    confs: list[float] = [float(c) for c in (getattr(info, "confs", None) or [])]
    steps = float(getattr(info, "line_txt_len", 0) or 0)
    if not steps or ["".join(c) for c in chars] != tokens or len(cols) != len(tokens):
        # No usable alignment: share the width by character count.
        total = max(1, len(text))
        out, pos = [], 0
        for t in tokens:
            start = text.index(t, pos)
            pos = start + len(t)
            out.append(OcrWord(t, 1.0, (ox + w * start / total, oy, ox + w * pos / total, oy + h)))
        return out
    span = max(w, REC_SHAPE_RATIO * h)  # padded input width, in crop pixels
    px = span / steps
    char_confs = iter(c for ch, c in zip(text, confs, strict=False) if not ch.isspace())
    step = statistics.median([b - a for c in cols for a, b in zip(c, c[1:], strict=False)] or [2]) * px
    out = []
    for i, (t, c) in enumerate(zip(tokens, cols, strict=True)):
        left = (c[0] * px - step / 2) if i == 0 else (cols[i - 1][-1] + c[0]) / 2 * px
        right = (c[-1] * px + step / 2) if i == len(tokens) - 1 else (c[-1] + cols[i + 1][0]) / 2 * px
        cc = [next(char_confs, 1.0) for _ in t]
        out.append(OcrWord(t, sum(cc) / len(cc), (ox + max(0.0, left), oy, ox + min(float(w), right), oy + h)))
    return out


def _stray_ink(gray: Array, text: list[Box], h: float) -> list[Box]:
    """Ink outside every detected text box (signatures, stamps, ticks, pictures), as boxes. Coarse grid of cells
    about half a line high, so a signature's strokes join into one blob; thin rules and specks are dropped."""
    cell = max(4, int(h / 2))
    ink = gray < 128
    pad = int(0.3 * h)
    for x0, y0, x1, y1 in text:
        ink[max(0, int(y0) - pad) : int(y1) + pad + 1, max(0, int(x0) - pad) : int(x1) + pad + 1] = False
    gh, gw = ink.shape[0] // cell, ink.shape[1] // cell
    if not gh or not gw:
        return []
    grid = ink[: gh * cell, : gw * cell].reshape(gh, cell, gw, cell).any(axis=(1, 3))
    seen = np.zeros_like(grid)
    out: list[Box] = []
    for sy, sx in zip(*np.nonzero(grid), strict=True):
        if seen[sy, sx]:
            continue
        stack, ys, xs = [(int(sy), int(sx))], [], []
        seen[sy, sx] = True
        while stack:
            y, x = stack.pop()
            ys.append(y)
            xs.append(x)
            for ny in range(max(0, y - 1), min(gh, y + 2)):
                for nx in range(max(0, x - 1), min(gw, x + 2)):
                    if grid[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
        box = (min(xs) * cell, min(ys) * cell, (max(xs) + 1) * cell, (max(ys) + 1) * cell)
        bw, bh = box[2] - box[0], box[3] - box[1]
        if min(bw, bh) >= h and len(ys) >= 6:  # a mark at least a line tall and wide, not a rule, underline or speck
            out.append((float(box[0]), float(box[1]), float(box[2]), float(box[3])))
    return out


def _merge(boxes: list[Box], h: float) -> list[Box]:
    """Join unread boxes closer than one line height (a signature is many strokes) into regions."""
    regions = list(boxes)
    merged = True
    while merged:
        merged = False
        for i in range(len(regions)):
            for j in range(i + 1, len(regions)):
                a, b = regions[i], regions[j]
                if a[0] - h <= b[2] and b[0] - h <= a[2] and a[1] - h <= b[3] and b[1] - h <= a[3]:
                    regions[i] = union([a, b])
                    del regions[j]
                    merged = True
                    break
            if merged:
                break
    return regions


def _unrotate(page: OcrPage, turn: int, uw: int, uh: int) -> None:
    """Map boxes from the upright frame (uw x uh) back into the input frame."""

    def pt(x: float, y: float) -> tuple[float, float]:
        # Inverse of PIL's counter-clockwise turn with expand: input width is uh for 90/270, uw for 180.
        if turn == 90:
            return uh - y, x
        if turn == 270:
            return y, uw - x
        return uw - x, uh - y

    def box(b: Box) -> Box:
        (ax, ay), (bx, by) = pt(b[0], b[1]), pt(b[2], b[3])
        return (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))

    for p in page.paragraphs:
        for ln in p.lines:
            ln.box = box(ln.box)
            ln.words = [OcrWord(w.text, w.conf, box(w.box)) for w in ln.words]
    page.unread = [box(b) for b in page.unread]
    page.figures = [box(b) for b in page.figures]
