"""OCR for PDF pages without a text layer (scans), ADR-0013. Blocks keep the PDF shape, so locate_pdf and the PDF
viewer work unchanged: word boxes are mapped from bitmap pixels to page user space by PDFium itself."""

import ctypes
from functools import partial

import pypdfium2 as pdfium
import pypdfium2.raw as raw

from backend.document_ir.models import IRBlock, PdfLocation, PdfRegion, VisionTask
from backend.ocr.blocks import page_blocks
from backend.ocr.engine import read_image
from backend.ocr.types import Box

DPI = 200
MAX_SIDE = 3000  # rendered bitmap's longest side, so large-format pages don't blow up memory


def ocr_page(
    page: pdfium.PdfPage, page_no: int, ordinal: int, section: list[str]
) -> tuple[list[IRBlock], list[VisionTask], list[str], dict[str, int]]:
    """Render, OCR and turn one page into PDF blocks + vision tasks. Returns blocks, tasks, section, page info."""
    w, h = page.get_size()
    scale = min(DPI / 72, MAX_SIDE / max(w, h, 1.0))
    img = page.render(scale=scale).to_pil()
    ocr = read_image(img)
    blocks, tasks, section = page_blocks(
        ocr,
        img,
        page_no=page_no,
        prefix="pdf",
        ordinal=ordinal,
        to_rect=partial(_to_user, page=page, size=img.size),
        to_location=partial(_location, page_no=page_no),
        section=section,
    )
    return blocks, tasks, section, {"page": page_no, "rotation": ocr.rotation, "chars": ocr.text_chars}


def is_scan(page: pdfium.PdfPage, share: float) -> bool:
    """Whether an image covers at least `share` of the page (a scanned page, as opposed to a sparse text page)."""
    w, h = page.get_size()
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = obj.get_bounds()
        if (right - left) * (top - bottom) >= share * w * h:
            return True
    return False


def _to_user(b: Box, page: pdfium.PdfPage, size: tuple[int, int]) -> list[float]:
    """Pixel box (top-left origin) -> [l, b, r, t] in unrotated user space, the frame PdfLocation uses."""
    (ax, ay), (bx, by) = _point(page, size, b[0], b[1]), _point(page, size, b[2], b[3])
    return [round(min(ax, bx), 2), round(min(ay, by), 2), round(max(ax, bx), 2), round(max(ay, by), 2)]


def _point(page: pdfium.PdfPage, size: tuple[int, int], x: float, y: float) -> tuple[float, float]:
    px, py = ctypes.c_double(), ctypes.c_double()
    raw.FPDF_DeviceToPage(page.raw, 0, 0, size[0], size[1], 0, int(round(x)), int(round(y)), px, py)
    return px.value, py.value


def _location(rects: list[list[float]], page_no: int) -> PdfLocation:
    return PdfLocation(regions=[PdfRegion(page=page_no, rects=rects)])
