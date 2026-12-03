"""Small screening samples of the pictures a file holds. Called by format modules inside the sandbox; pure."""

import io
import warnings
from collections.abc import Iterable

from PIL import Image, UnidentifiedImageError

SIDE = 256  # the classifier reads 224 x 224; a little margin keeps the resize honest
MIN_SIDE = 48  # icons, bullets and rules are not pictures worth screening
MAX_PIXELS = 50_000_000  # an embedded picture larger than this is not decoded (decompression bombs)
MAX_BYTES = 40 * 1024 * 1024  # an embedded picture file larger than this is skipped
RASTER = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM", b"RIFF", b"II*\x00", b"MM\x00*")  # png jpeg gif bmp webp tiff


def sample(img: Image.Image) -> bytes | None:
    """One picture as a small RGB JPEG, or None when it is too small to matter."""
    if min(img.size) < MIN_SIDE:
        return None
    frame = img.convert("RGB")
    frame.thumbnail((SIDE, SIDE))
    buf = io.BytesIO()
    frame.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def from_bytes(data: bytes) -> bytes | None:
    """An embedded picture file (DOCX/PPTX media, PDF image) as a sample; None when it can't or needn't be read."""
    if len(data) > MAX_BYTES or not data.startswith(RASTER):
        return None  # vector pictures (EMF/WMF/SVG) and unknown data are skipped
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data))
            if img.width * img.height > MAX_PIXELS:
                return None
            img.load()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError, Warning):
        return None
    return sample(img)


def spread(items: Iterable[bytes | None], limit: int) -> list[bytes]:
    """At most `limit` samples, chosen evenly across the file so no part of it goes unscreened by position."""
    kept = [s for s in items if s]
    if len(kept) <= limit:
        return kept
    step = len(kept) / limit
    return [kept[int(i * step)] for i in range(limit)]
