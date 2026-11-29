"""XML handler: generic XML data files (owner decision 2026-11-29: no SVG, no XHTML)."""

import codecs
from pathlib import Path
from typing import Any

from backend.document_ir.models import ExtractLimits, ExtractResult
from backend.extraction.formats.text.decode import looks_like_text
from backend.extraction.formats.xml.extractor import extract_xml


class XmlHandler:
    name: str = "xml"
    label: str = "XML"
    extensions: tuple[str, ...] = (".xml", ".xsd", ".xsl", ".rss", ".atom", ".gpx", ".kml", ".plist")
    media_type: str = "application/xml"

    def sniff(self, head: bytes) -> bool:
        # No magic bytes: text whose first non-blank character is "<". Binary plists fail here.
        if not looks_like_text(head[:4096]):
            return False
        if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return True
        return head.removeprefix(codecs.BOM_UTF8).lstrip(b" \t\r\n")[:1] in (b"<", b"")

    def extract(self, path: Path, limits: ExtractLimits) -> ExtractResult:
        return extract_xml(path, limits)

    def extent(self, page_count: int | None, meta: dict[str, Any]) -> str | None:
        n = meta.get("line_count")
        return None if n is None else f"{n:,} line{'' if n == 1 else 's'}"
