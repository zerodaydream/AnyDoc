"""Cells of one worksheet, from the IR only (the cell mapping is extraction/tabular/locate.py)."""

from typing import Any

from backend.document_ir.models import XlsxLocation
from backend.extraction.formats.xlsx.formula import sheet_ref
from backend.extraction.tabular.locate import cells, label_cells
from backend.extraction.tabular.table import column_letter


def locate_xlsx(content: str, page: int | None, format_metadata: dict[str, Any], start: int, end: int) -> XlsxLocation:
    return XlsxLocation(
        sheet=format_metadata["sheet"],
        sheet_name=format_metadata["sheet_name"],
        **cells(content, format_metadata, start, end),
    )


def label_xlsx(location: dict[str, Any]) -> str:
    """One rectangle: the Excel reference ("Sales!B12", "'Q3 2026'!B3:D5"). Otherwise the sheet and the rows:
    "Sales, 47 rows, Region and Units"."""
    regions = location["regions"]
    name = location["sheet_name"]
    if len(regions) == 1 and not location.get("truncated"):
        r = regions[0]
        a = f"{column_letter(r['col_start'])}{r['row_start']}"
        b = f"{column_letter(r['col_end'])}{r['row_end']}"
        return f"{sheet_ref(name)}!{a}" + (f":{b}" if b != a else "")
    return f"{name}, {label_cells(location)}" if regions else name
