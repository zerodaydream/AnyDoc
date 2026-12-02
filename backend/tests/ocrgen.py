"""Test inputs with known truth for OCR: text pages as images, and scanned PDFs (a page-sized image, no text layer)."""

import io
import math
import random
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFont

# (regular, bold): macOS Arial, else Noto Sans (installed in the backend image). Tests that need a font skip without.
_FONTS = [
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
]
FONT, BOLD = next((pair for pair in _FONTS if Path(pair[0]).is_file()), _FONTS[0])


@dataclass
class Placed:
    text: str
    box: tuple[float, float, float, float]  # pixels, top-left origin


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(BOLD if bold else FONT, size)


def text_page(
    lines: list[str], size: tuple[int, int] = (1200, 900), pt: int = 30, heading: str | None = None
) -> tuple[Image.Image, list[Placed]]:
    """White page with an optional large heading and body lines; returns where each line was drawn."""
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    placed: list[Placed] = []
    y = 60
    if heading:
        f = font(int(pt * 1.8), bold=True)
        box = d.textbbox((70, y), heading, font=f)
        d.text((70, y), heading, font=f, fill="black")
        placed.append(Placed(heading, box))
        y = int(box[3]) + int(pt * 1.4)
    f = font(pt)
    for t in lines:
        box = d.textbbox((70, y), t, font=f)
        d.text((70, y), t, font=f, fill="black")
        placed.append(Placed(t, box))
        y = int(box[3]) + int(pt * 0.5)
    return img, placed


def scribble(img: Image.Image, x: int, y: int, width: int = 360, seed: int = 3) -> tuple[int, int, int, int]:
    """A signature-like stroke the text detector won't read; returns its box."""
    rnd = random.Random(seed)
    pts = [(x + i * width / 120, y + 22 * math.sin(i / 6) + rnd.randint(-6, 6)) for i in range(120)]
    ImageDraw.Draw(img).line(pts, fill="black", width=4)
    return x, y - 30, x + width, y + 30


def save(img: Image.Image, fmt: str, **kw: object) -> bytes:
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


def scanned_pdf(pages: list[Image.Image], size: tuple[float, float] = (612, 792), rotate: int = 0) -> bytes:
    """Each image stretched over a page of `size` points: a scan, no text layer."""
    doc = pdfium.PdfDocument.new()
    for im in pages:
        page = doc.new_page(*size)
        obj = pdfium.PdfImage.new(doc)
        obj.set_bitmap(pdfium.PdfBitmap.from_pil(im))
        obj.set_matrix(pdfium.PdfMatrix().scale(*size))
        page.insert_obj(obj)
        page.gen_content()
        if rotate:
            page.set_rotation(rotate)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
