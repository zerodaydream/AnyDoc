"""JSON and JSON Lines handlers: one module, two validated formats (the stored original keeps no extension)."""

import codecs
from pathlib import Path
from typing import Any

from backend.document_ir.models import ExtractLimits, ExtractResult
from backend.extraction.formats.json.extractor import extract_json
from backend.extraction.formats.text.decode import looks_like_text

_STARTS = b'{["-0123456789tfn'


def _first_value_byte(head: bytes, comments: bool) -> bytes:
    """First byte that isn't whitespace or (in .json) a comment; b"" when the head has none."""
    t = head.removeprefix(codecs.BOM_UTF8)
    while True:
        t = t.lstrip(b" \t\r\n")
        if comments and t.startswith(b"//"):
            nl = t.find(b"\n")
            t = b"" if nl < 0 else t[nl:]
        elif comments and t.startswith(b"/*"):
            close = t.find(b"*/")
            t = b"" if close < 0 else t[close + 2 :]
        else:
            return t[:1]


class JsonHandler:
    def __init__(self, name: str, label: str, extensions: tuple[str, ...], lines_mode: bool) -> None:
        self.name, self.label, self.extensions, self.lines_mode = name, label, extensions, lines_mode
        self.media_type = "application/x-ndjson" if lines_mode else "application/json"

    def sniff(self, head: bytes) -> bool:
        # No magic bytes: text whose first value starts like JSON. The full parse happens in extract().
        if not looks_like_text(head[:4096]):
            return False
        if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return True
        first = _first_value_byte(head, comments=not self.lines_mode)
        return not first or first in _STARTS

    def extract(self, path: Path, limits: ExtractLimits) -> ExtractResult:
        return extract_json(path, limits, self.lines_mode)

    def extent(self, page_count: int | None, meta: dict[str, Any]) -> str | None:
        if self.lines_mode:
            n = meta.get("records")
            return None if n is None else f"{n:,} record{'' if n == 1 else 's'}"
        n = meta.get("line_count")
        return None if n is None else f"{n:,} line{'' if n == 1 else 's'}"


JSON = JsonHandler("json", "JSON", (".json", ".jsonc"), lines_mode=False)
JSONL = JsonHandler("jsonl", "JSON Lines", (".jsonl", ".ndjson"), lines_mode=True)
