"""PPTX format handler: detection and extent (ADR-0012)."""

from pathlib import Path
from typing import Any

from backend.document_ir.models import ExtractLimits, ExtractResult
from backend.extraction.formats.pptx.extractor import extract_pptx
from backend.extraction.ooxml import CFB_MAGIC


class PptxHandler:
    name: str = "pptx"
    label: str = "PowerPoint (.pptx)"
    extensions: tuple[str, ...] = (".pptx",)
    media_type: str = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

    def sniff(self, head: bytes) -> bool:
        # A ZIP package; password-protected (and legacy .ppt) files are OLE files, refused by extract() with a message.
        return head.startswith(b"PK\x03\x04") or head.startswith(CFB_MAGIC)

    def extract(self, path: Path, limits: ExtractLimits) -> ExtractResult:
        return extract_pptx(path, limits)

    def extent(self, page_count: int | None, meta: dict[str, Any]) -> str | None:
        n = meta.get("slides", page_count)
        return None if n is None else f"{n:,} slide{'' if n == 1 else 's'}"
