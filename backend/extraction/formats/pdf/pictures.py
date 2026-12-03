"""Screening samples of the pictures on a PDF page (moderation): its largest images, decoded at native size, or the
page rendered small when an image is too large or can't be decoded alone. Runs in the sandbox."""

import pypdfium2 as pdfium
import pypdfium2.raw as raw

from backend.moderation.samples import sample

MIN_SHARE = 0.01  # images covering less of the page are logos, bullets and rules
PER_PAGE = 8  # largest images per page; a page with more is also screened as a whole
MAX_PIXELS = 25_000_000  # larger images are screened through the page render instead of decoded alone
PAGE_SIDE = 1024


def page_pictures(page: pdfium.PdfPage) -> list[bytes | None]:
    w, h = page.get_size()
    found: list[tuple[float, pdfium.PdfImage]] = []
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = obj.get_bounds()
        area = (right - left) * (top - bottom)
        if area >= MIN_SHARE * w * h and isinstance(obj, pdfium.PdfImage):
            found.append((area, obj))
    if not found:
        return []
    found.sort(key=lambda f: f[0], reverse=True)
    out: list[bytes | None] = []
    whole = len(found) > PER_PAGE
    for _, img in found[:PER_PAGE]:
        px_w, px_h = img.get_px_size()
        if px_w * px_h > MAX_PIXELS:
            whole = True
            continue
        try:
            out.append(sample(img.get_bitmap(render=False).to_pil()))
        except Exception:  # noqa: BLE001 - unusual colour spaces and filters: the page render still shows it
            whole = True
    if whole:
        out.append(sample(page.render(scale=PAGE_SIDE / max(w, h, 1.0)).to_pil()))
    return out
