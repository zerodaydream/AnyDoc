"""Image format handler: detection by magic bytes and extent (ADR-0013)."""

from pathlib import Path
from typing import Any

from backend.document_ir.models import ExtractLimits, ExtractResult
from backend.extraction.formats.image.extractor import extract_image

_HEIF_BRANDS = (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1")


class ImageHandler:
    name: str = "image"
    label: str = "Image"
    extensions: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".gif", ".bmp", ".heic", ".heif")
    # The viewer shows renditions; the original is offered as a download, never rendered by the browser.
    media_type: str = "application/octet-stream"
    uses_ocr: bool = True

    def sniff(self, head: bytes) -> bool:
        return (
            head.startswith(
                (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"BM", b"II*\x00", b"MM\x00*")
            )
            or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
            or (head[4:8] == b"ftyp" and head[8:12] in _HEIF_BRANDS)
        )

    def extract(self, path: Path, limits: ExtractLimits) -> ExtractResult:
        return extract_image(path, limits)

    def extent(self, page_count: int | None, meta: dict[str, Any]) -> str | None:
        if page_count and page_count > 1:
            return f"{page_count:,} pages"
        p = (meta.get("pages") or [{}])[0]
        return f"{p['w']:,} × {p['h']:,} px" if "w" in p else None
