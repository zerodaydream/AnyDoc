"""Image -> IR blocks via local OCR, plus vision tasks for pictures and unread ink (ADR-0013). Runs in the sandbox.

Each frame (multi-page TIFF; first frame of GIF/HEIC) is decoded, EXIF-rotated and flattened onto white, then OCR'd.
Renditions: one upright WebP per page and `ocr.json` (lines, word boxes, confidences) for the viewer's text layer.
"""

import gzip
import io
import json
import warnings
from functools import partial
from importlib.metadata import version
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits, ExtractResult, ImageLocation, ImageRegion, IRBlock, VisionTask
from backend.extraction.progress import report
from backend.moderation.samples import sample
from backend.ocr.blocks import page_blocks
from backend.ocr.engine import read_image
from backend.ocr.types import Box, OcrPage

MAX_PIXELS = 100_000_000  # per frame; larger files are refused before decoding (decompression bombs)
MAX_SIDE = 4096  # frames are downscaled to this before OCR; renditions use the same size, so rects line up
FORMATS = {"PNG", "JPEG", "MPO", "WEBP", "TIFF", "GIF", "BMP", "HEIF"}
MULTI_FRAME = {"TIFF"}  # every page read; other formats use their first (primary) image
ANIMATION_SAMPLES = 16  # later frames of an animation are only screened
ENGINE = f"rapidocr-{version('rapidocr')} PP-OCRv6-small"


def extract_image(path: Path, limits: ExtractLimits) -> ExtractResult:
    with _open(path) as im:
        fmt = im.format or ""
        if fmt not in FORMATS:
            raise InvalidFile("unsupported_image", f"{fmt or 'This'} images aren't supported.")
        frames = getattr(im, "n_frames", 1) if fmt in MULTI_FRAME else 1
        if frames > limits.max_pages:
            raise InvalidFile("too_many_pages", f"This image has {frames} pages; the limit is {limits.max_pages}.")
        blocks: list[IRBlock] = []
        tasks: list[VisionTask] = []
        renditions: dict[str, bytes] = {}
        pages: list[dict[str, Any]] = []
        section: list[str] = []
        pictures: list[bytes | None] = []
        for i in range(frames):
            report(i / frames, "Reading the text" if frames == 1 else f"Reading page {i + 1} of {frames}")
            im.seek(i)
            _check_size(im)
            frame = _upright(im)
            pictures.append(sample(frame))
            ocr = read_image(frame)
            n = i + 1
            w, h = frame.size
            out, todo, section = page_blocks(
                ocr,
                frame,
                page_no=n,
                prefix="img",
                ordinal=len(blocks),
                to_rect=partial(_norm, w=w, h=h),
                to_location=partial(_location, page=n),
                section=section,
            )
            blocks += out
            tasks += todo
            renditions[f"page-{n}.webp"] = _webp(frame)
            pages.append(_page_json(n, ocr))
        pictures += _animation_frames(im, frames)
    report(1.0, "Read the text")
    if sum(len(b.content) for b in blocks) > limits.max_chars:
        raise InvalidFile("too_much_text", "This image holds more text than allowed.")
    renditions["ocr.json"] = gzip.compress(json.dumps({"pages": pages}, separators=(",", ":")).encode(), mtime=0)
    return ExtractResult(
        page_count=frames,
        blocks=blocks,
        vision=tasks,
        pictures=[p for p in pictures if p],
        renditions=renditions,
        metadata={
            "image_format": fmt,
            "pages": [{"w": p["w"], "h": p["h"], "rotation": p["rotation"]} for p in pages],
            "ocr": {
                "engine": ENGINE,
                "chars": sum(p["chars"] for p in pages),
                "unread": sum(p["unread"] for p in pages),
            },
        },
    )


def _open(path: Path) -> Image.Image:
    import pi_heif

    pi_heif.register_heif_opener()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)  # our own limit below is the guard
            im = Image.open(path)
    except Image.DecompressionBombError as e:
        raise InvalidFile("image_too_large", "This image has too many pixels to read safely.") from e
    except (UnidentifiedImageError, OSError, SyntaxError) as e:
        raise InvalidFile("malformed_image", "This image couldn't be opened: the file is damaged.") from e
    _check_size(im)
    return im


def _animation_frames(im: Image.Image, read: int) -> list[bytes | None]:
    """Screening samples of an animation's frames that were not read (GIF, WebP, APNG), at most ANIMATION_SAMPLES."""
    total = getattr(im, "n_frames", 1)
    if total <= read:
        return []
    step = max(1, (total - read) // ANIMATION_SAMPLES)
    out: list[bytes | None] = []
    for i in range(read, total, step)[:ANIMATION_SAMPLES]:
        im.seek(i)
        out.append(sample(_upright(im)))
    return out


def _check_size(im: Image.Image) -> None:
    """Refuse a frame before decoding its pixels (the header gives the size): decompression bombs."""
    if im.width * im.height > MAX_PIXELS:
        raise InvalidFile("image_too_large", "This image has too many pixels to read safely.")


def _upright(im: Image.Image) -> Image.Image:
    """The current frame, EXIF-rotated, transparency flattened onto white, at most MAX_SIDE on its longest side."""
    try:
        frame = ImageOps.exif_transpose(im.copy())
        frame.load()
    except (OSError, SyntaxError, ValueError) as e:
        raise InvalidFile("malformed_image", "This image couldn't be decoded: the file is damaged.") from e
    if frame.mode in ("RGBA", "LA", "PA") or (frame.mode == "P" and "transparency" in frame.info):
        rgba = frame.convert("RGBA")
        white = Image.new("RGB", rgba.size, "white")
        white.paste(rgba, mask=rgba.getchannel("A"))
        frame = white
    frame = frame.convert("RGB")
    frame.thumbnail((MAX_SIDE, MAX_SIDE))
    return frame


def _location(rects: list[list[float]], page: int) -> ImageLocation:
    return ImageLocation(regions=[ImageRegion(page=page, rects=rects)])


def _norm(b: Box, w: int, h: int) -> list[float]:
    return [round(b[0] / w, 5), round(b[1] / h, 5), round(b[2] / w, 5), round(b[3] / h, 5)]


def _webp(frame: Image.Image) -> bytes:
    buf = io.BytesIO()
    frame.save(buf, "WEBP", quality=88, method=4)
    return buf.getvalue()


def _page_json(n: int, ocr: OcrPage) -> dict[str, Any]:
    """What the viewer's text layer needs: lines with word boxes (normalised) and confidences."""
    w, h = ocr.width, ocr.height
    lines = [
        {
            "conf": round(ln.conf, 3),
            "words": [[w_.text, round(w_.conf, 3), *_norm(w_.box, w, h)] for w_ in ln.words],
        }
        for p in ocr.paragraphs
        for ln in p.lines
    ]
    return {
        "page": n,
        "image": f"page-{n}.webp",
        "w": w,
        "h": h,
        "rotation": ocr.rotation,
        "lines": lines,
        "chars": ocr.text_chars,
        "unread": len(ocr.unread),
    }
