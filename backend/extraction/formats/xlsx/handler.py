from pathlib import Path
from typing import Any

from backend.document_ir.models import ExtractLimits, ExtractResult
from backend.extraction.formats.xlsx.extractor import extract_xlsx
from backend.extraction.ooxml import CFB_MAGIC


def _n(n: int, unit: str) -> str:
    return f"{n:,} {unit}{'' if n == 1 else 's'}"


class XlsxHandler:
    name: str = "xlsx"
    label: str = "Excel (.xlsx)"
    extensions: tuple[str, ...] = (".xlsx",)
    media_type: str = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    def sniff(self, head: bytes) -> bool:
        # A .xlsx is a ZIP package. Password-protected ones (and renamed .xls files) are OLE files; extract() says so.
        return head.startswith(b"PK\x03\x04") or head.startswith(CFB_MAGIC)

    def extract(self, path: Path, limits: ExtractLimits) -> ExtractResult:
        return extract_xlsx(path, limits)

    def extent(self, page_count: int | None, meta: dict[str, Any]) -> str | None:
        sheets = meta.get("sheets")
        if not sheets:
            return None
        rows = sum(int(s.get("data_rows") or 0) for s in sheets)
        if len(sheets) == 1:
            return f"{_n(rows, 'row')}, {_n(int(sheets[0].get('column_count') or 0), 'column')}"
        return f"{_n(len(sheets), 'sheet')}, {_n(rows, 'row')}"
