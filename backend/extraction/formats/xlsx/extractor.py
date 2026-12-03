"""XLSX -> IR blocks + the viewer's sheet data (ADR-0007).

1. workbook.py reads the package; evaluate.py computes formulas that have no saved result.
2. Every cell gets the text the spreadsheet shows (numfmt.py; dates in ISO form). The exact number behind a rounded
   display is kept for computations ("1,235" shown, 1234.56 summed).
3. Each worksheet becomes a table (extraction/tabular): header found as in CSV, row blocks with every cell's span,
   rows and columns numbered as the spreadsheet numbers them. The sheet's name is the blocks' section.
4. Formulas are part of the text: under a row, `Formula in D5: =SUM(D2:D4)`, marked when EveryDoc computed the result
   (the file had none) or couldn't compute it (and why). Hidden sheets, rows and columns are read and labelled.
5. The viewer gets one JSON file per sheet (renditions, stored next to the original): the shown text of every cell,
   its kind, formulas, merged ranges, hidden rows/columns and widths. The browser never parses the workbook.

Pure function, no DB, no network: runs inside the parsing sandbox.
"""

import gzip
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits, ExtractResult, IRBlock
from backend.extraction.formats.xlsx.evaluate import Computed, compute_workbook
from backend.extraction.formats.xlsx.locate import locate_xlsx
from backend.extraction.formats.xlsx.numfmt import format_number
from backend.extraction.formats.xlsx.values import CellValue, XlError
from backend.extraction.formats.xlsx.workbook import Sheet, Workbook, read_workbook
from backend.extraction.ooxml import media_pictures
from backend.extraction.tabular.blocks import Notes, profile, table_blocks
from backend.extraction.tabular.table import MAX_COLUMNS, Table, column_letter, make_table, to_number

MAX_FORMULA_NOTES = 500  # per sheet; formulas whose result EveryDoc computed (or couldn't) are always noted
COMPUTED_NOTE = "no saved result; computed by EveryDoc"
UNCOMPUTED_NOTE = "no saved result; EveryDoc couldn't compute it"


@dataclass(slots=True)
class CellView:
    text: str
    kind: str  # n number, d date, s text, b logical, e error, " " blank
    exact: float | None
    formula: str | None
    status: str  # "" (the file's value), "computed", "uncomputed"
    reason: str | None = None


def show(value: CellValue, fmt: str, date1904: bool) -> tuple[str, str, float | None]:
    """(text, kind, exact number in display units) for a cell value under number format `fmt`."""
    if value is None:
        return "", " ", None
    if isinstance(value, bool):
        return ("TRUE" if value else "FALSE"), "b", None
    if isinstance(value, XlError):
        return value.code, "e", None
    if isinstance(value, float):
        s = format_number(value, fmt, date1904)
        return s.text, s.kind, s.exact
    return value, "s", None


def sheet_label(sheet: Sheet) -> str:
    return f"Sheet {sheet.name}" + (" (hidden sheet)" if sheet.state != "visible" else "")


def _shown_cells(
    book: Workbook, index: int, computed: dict[tuple[int, int, int], Computed]
) -> dict[tuple[int, int], CellView]:
    sheet = book.sheets[index]
    out: dict[tuple[int, int], CellView] = {}
    for (r, c), cell in sheet.cells.items():
        status, reason, value = "", None, cell.value
        if cell.formula is not None and not cell.cached:
            result = computed.get((index, r, c))
            if result is not None and result.reason is None:
                status, value = "computed", result.value
            else:
                status, value, reason = "uncomputed", None, result.reason if result else "it wasn't computed"
        fmt = book.formats[cell.style] if cell.style < len(book.formats) else "General"
        text, kind, exact = show(value, fmt, book.date1904)
        out[(r, c)] = CellView(text, kind, exact, cell.formula, status, reason)
    return out


def _table(sheet: Sheet, cells: dict[tuple[int, int], CellView]) -> Table:
    width = sheet.max_col + 1
    if width > MAX_COLUMNS:
        raise InvalidFile("too_wide", f"Sheet {sheet.name!r} has {width:,} columns; the limit is {MAX_COLUMNS:,}.")
    rows: list[list[str]] = [[] for _ in range(sheet.max_row)]
    exact: dict[tuple[int, int], float] = {}
    for (r, c), s in cells.items():
        if not s.text:
            continue
        row = rows[r - 1]
        if not row:  # every non-blank row spans the sheet's width, as a CSV record does: a title in A1 alone
            row.extend([""] * width)  # then reads as a sparse title line, not as a one-column header
        row[c] = s.text
        # Keep the exact number when the shown text doesn't give it back ("1,235" for 1234.56, "12%" is 12 already).
        if s.exact is not None and to_number(s.text) != s.exact:
            exact[(r, c)] = s.exact
    table = make_table(rows, exact)
    for c in sheet.hidden_cols:
        if c < len(table.columns):
            table.columns[c] += " (hidden column)"
    return table


def _notes(cells: dict[tuple[int, int], CellView]) -> Notes:
    """`Formula in D5: =SUM(D2:D4)` lines; the formula text maps to its cell."""
    formulas = sorted((k, s) for k, s in cells.items() if s.formula is not None)
    keep_all = len(formulas) <= MAX_FORMULA_NOTES
    notes: Notes = {}
    for (r, c), s in formulas:
        if not keep_all and not s.status:
            continue
        lead = f"Formula in {column_letter(c)}{r}: "
        formula = "=" + " ".join((s.formula or "").split())
        tail = ""
        if s.status == "computed":
            tail = f" ({COMPUTED_NOTE})"
        elif s.status == "uncomputed":
            tail = f" ({UNCOMPUTED_NOTE}: {s.reason})"
        notes.setdefault(r, []).append((lead + formula + tail, [(len(lead), len(lead) + len(formula), c)]))
    return notes


def _row_label(hidden: set[int]) -> Callable[[int], str]:
    return lambda n: f"Row {n} (hidden row): " if n in hidden else f"Row {n}: "


def key(rc: tuple[int, int]) -> str:
    return f"{rc[0]}:{rc[1]}"


def _rendition(sheet: Sheet, index: int, table: Table, cells: dict[tuple[int, int], CellView]) -> bytes:
    rows: dict[int, dict[int, CellView]] = {}
    for (r, c), s in cells.items():
        rows.setdefault(r, {})[c] = s
    out_rows = []
    for r in sorted(rows):
        by_col = rows[r]
        last = max(by_col)
        texts = [by_col[c].text if c in by_col else "" for c in range(last + 1)]
        kinds = "".join(by_col[c].kind if c in by_col else " " for c in range(last + 1))
        out_rows.append([r, texts, kinds])
    data: dict[str, Any] = {
        "index": index,
        "name": sheet.name,
        "state": sheet.state,
        "rows": sheet.max_row,
        "cols": sheet.max_col + 1,
        "header_row": table.header_row,
        "cells": out_rows,
        "formulas": {key(k): "=" + s.formula for k, s in cells.items() if s.formula is not None},
        "computed": sorted(key(k) for k, s in cells.items() if s.status == "computed"),
        "uncomputed": {key(k): s.reason for k, s in cells.items() if s.status == "uncomputed"},
        "merged": [list(m) for m in sheet.merged],
        "hidden_rows": sorted(sheet.hidden_rows),
        "hidden_cols": sorted(sheet.hidden_cols),
        "widths": {str(c): w for c, w in sorted(sheet.widths.items())},
    }
    return gzip.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(), mtime=0)


def extract_xlsx(path: Path, limits: ExtractLimits) -> ExtractResult:
    book = read_workbook(path)
    computed = compute_workbook(book)
    blocks: list[IRBlock] = []
    sheets_meta: list[dict[str, Any]] = []
    renditions: dict[str, bytes] = {}
    chars = 0
    for i, sheet in enumerate(book.sheets):
        cells = _shown_cells(book, i, computed)
        chars += sum(len(s.text) for s in cells.values())
        if chars > limits.max_chars:
            raise InvalidFile("too_long", f"This workbook has more than {limits.max_chars:,} characters of cell text.")
        table = _table(sheet, cells) if sheet.cells else make_table([])
        meta = {"sheet": i, "sheet_name": sheet.name}
        if sheet.cells:
            blocks += table_blocks(
                table,
                f"xlsx:{i}",
                locate_xlsx,
                meta,
                _notes(cells),
                first_ordinal=len(blocks),
                section=[sheet_label(sheet)],
                row_label=_row_label(sheet.hidden_rows),
            )
        renditions[f"sheet-{i}.json"] = _rendition(sheet, i, table, cells)
        statuses = [s.status for s in cells.values()]
        sheets_meta.append(
            {
                "name": sheet.name,
                "state": sheet.state,
                "row_count": sheet.max_row,
                "data_rows": len(table.data_rows()),
                "column_count": len(table.columns),
                "header_row": table.header_row,
                "columns": profile(table),
                "formulas": sum(1 for s in cells.values() if s.formula is not None),
                "computed": statuses.count("computed"),
                "uncomputed": statuses.count("uncomputed"),
            }
        )
    if not blocks:
        if pictures := media_pictures(path):  # screened before the pipeline finds nothing to index
            return ExtractResult(page_count=None, blocks=[], pictures=pictures)
        raise InvalidFile("no_rows", "This workbook has no values in it.")
    index = [{k: m[k] for k in ("name", "state", "row_count", "column_count")} for m in sheets_meta]
    renditions["workbook.json"] = gzip.compress(
        json.dumps({"sheets": index, "date1904": book.date1904}, ensure_ascii=False).encode(), mtime=0
    )
    return ExtractResult(
        page_count=None,
        blocks=blocks,
        pictures=media_pictures(path),
        metadata={
            "sheet_count": len(book.sheets),
            "sheets": sheets_meta,
            "cell_count": sum(len(s.cells) for s in book.sheets),
            "formula_count": sum(m["formulas"] for m in sheets_meta),
            "computed_count": sum(m["computed"] for m in sheets_meta),
            "uncomputed_count": sum(m["uncomputed"] for m in sheets_meta),
            "date1904": book.date1904,
            "extractor": "xlsx-stdlib",
        },
        renditions=renditions,
    )
