"""XLSX package -> Workbook: worksheets with their cells (value, style, formula), merged ranges, hidden rows and
columns, column widths; defined names; number formats. Read with stdlib zipfile + ElementTree through
extraction/ooxml.py (size/ratio caps, no DTDs). Worksheets are streamed with iterparse.

Cells keep what the file says. A formula cell's value is the result Excel saved with the file (`cached`); a formula
with no saved result has value None and `cached` False: evaluate.py computes it. Shared formulas are expanded to
each cell's own formula text (relative references shifted), so every formula cell reads on its own.

Pure functions, no DB, no network: runs inside the parsing sandbox.
"""

import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree as ET

from backend.core.errors import InvalidFile
from backend.extraction.formats.xlsx.formula import shift_formula
from backend.extraction.formats.xlsx.numfmt import BUILTIN
from backend.extraction.formats.xlsx.values import ERRORS, CellValue, XlError
from backend.extraction.ooxml import Package, attr, child, children, local, open_package

MAIN_TYPES = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml",
)
MACRO_TYPES = (
    "application/vnd.ms-excel.sheet.macroEnabled.main+xml",
    "application/vnd.ms-excel.template.macroEnabled.main+xml",
)
MAX_CELLS = 2_000_000  # filled cells in the whole workbook
MAX_SHEET_COLUMNS = 1000
MAX_ROW = 1_048_576
_REF = re.compile(r"^\$?([A-Za-z]{1,3})\$?([0-9]+)$")

SheetState = Literal["visible", "hidden", "veryHidden"]


@dataclass(slots=True)
class Cell:
    value: CellValue
    style: int = 0
    formula: str | None = None  # without the leading "="
    cached: bool = True  # the value is the file's own (a literal, or a formula result Excel saved)


@dataclass(slots=True)
class Sheet:
    name: str
    state: SheetState
    cells: dict[tuple[int, int], Cell]  # (row 1-based, col 0-based)
    merged: list[tuple[int, int, int, int]] = field(default_factory=list)  # r0, c0, r1, c1 inclusive
    hidden_rows: set[int] = field(default_factory=set)
    hidden_cols: set[int] = field(default_factory=set)
    widths: dict[int, float] = field(default_factory=dict)  # col -> width in characters

    @property
    def max_row(self) -> int:
        return max((r for r, _ in self.cells), default=0)

    @property
    def max_col(self) -> int:
        return max((c for _, c in self.cells), default=-1)


@dataclass(slots=True)
class Workbook:
    sheets: list[Sheet]
    names: dict[str, str]  # defined name (upper case; "SHEET!NAME" for sheet-scoped ones) -> formula text
    formats: list[str]  # cell style index -> number format code
    date1904: bool = False

    def sheet_index(self, name: str) -> int | None:
        key = name.casefold()
        return next((i for i, s in enumerate(self.sheets) if s.name.casefold() == key), None)


def col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n - 1


def parse_ref(ref: str) -> tuple[int, int]:
    """ "B12" -> (12, 1)."""
    m = _REF.match(ref)
    if not m:
        raise ValueError(ref)
    return int(m.group(2)), col_index(m.group(1))


def _text(el: ET.Element | None) -> str:
    """Text of a string item: <t>, or rich-text runs <r><t>; phonetic hints (<rPh>) left out."""
    if el is None:
        return ""
    t = child(el, "t")
    if t is not None:
        return t.text or ""
    return "".join(t.text or "" for r in children(el, "r") if (t := child(r, "t")) is not None)


def _shared_strings(pkg: Package, part: str | None) -> list[str]:
    root = pkg.read(part) if part else None
    return [_text(si) for si in children(root, "si")] if root is not None else []


def _formats(pkg: Package, part: str | None) -> list[str]:
    root = pkg.read(part) if part else None
    if root is None:
        return []
    custom = {}
    if (fmts := child(root, "numFmts")) is not None:
        for f in children(fmts, "numFmt"):
            custom[int(attr(f, "numFmtId") or 0)] = attr(f, "formatCode") or "General"
    out: list[str] = []
    if (xfs := child(root, "cellXfs")) is not None:
        for xf in children(xfs, "xf"):
            fid = int(attr(xf, "numFmtId") or 0)
            out.append(custom.get(fid) or BUILTIN.get(fid, "General"))
    return out


def _value(raw: str | None, kind: str | None, strings: list[str]) -> CellValue:
    if kind == "s":
        try:
            return strings[int(raw or "")]
        except (ValueError, IndexError):
            raise InvalidFile("parse_failed", "This Excel file is damaged (a cell points at a missing text).") from None
    if kind in ("str", "inlineStr", "d"):  # "d" = ISO 8601 date text, kept as written
        return raw or ""
    if kind == "b":
        return raw == "1"
    if kind == "e":
        return XlError(raw if raw in ERRORS else "#VALUE!")
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except ValueError:
        raise InvalidFile("parse_failed", "This Excel file is damaged (a number cell holds text).") from None


class _Count:
    def __init__(self) -> None:
        self.cells = 0


def _read_sheet(pkg: Package, part: str, name: str, state: SheetState, strings: list[str], count: _Count) -> Sheet:
    data = pkg.raw(part)
    if data is None:
        raise InvalidFile("parse_failed", f"This Excel file is damaged (sheet {name!r} is missing).")
    sheet = Sheet(name, state, {})
    shared: dict[str, tuple[str, int, int]] = {}  # si -> (formula, row, col) of the cell that defines it
    row_no, col_no = 0, -1
    try:
        for event, el in ET.iterparse(io.BytesIO(data), events=("start", "end")):  # noqa: S314 - raw() refuses DTDs
            tag = local(el.tag)
            if event == "start":
                if tag == "row":
                    row_no, col_no = int(attr(el, "r") or row_no + 1), -1
                    if attr(el, "hidden") in ("1", "true"):
                        sheet.hidden_rows.add(row_no)
                continue
            if tag == "c":
                ref = attr(el, "r")
                if ref:
                    row_no, col_no = parse_ref(ref)
                else:
                    col_no += 1
                if col_no >= MAX_SHEET_COLUMNS or row_no > MAX_ROW:
                    raise InvalidFile(
                        "too_wide", f"Sheet {name!r} uses more than {MAX_SHEET_COLUMNS:,} columns; that's the limit."
                    )
                _cell(sheet, el, row_no, col_no, strings, shared, count)
                el.clear()
            elif tag == "row":
                el.clear()
            elif tag == "col":
                lo, hi = int(attr(el, "min") or 1) - 1, min(int(attr(el, "max") or 1), MAX_SHEET_COLUMNS) - 1
                width, hidden = attr(el, "width"), attr(el, "hidden") in ("1", "true")
                for c in range(lo, hi + 1):
                    if hidden:
                        sheet.hidden_cols.add(c)
                    if width:
                        sheet.widths[c] = float(width)
            elif tag == "mergeCell" and (ref := attr(el, "ref")) and ":" in ref:
                a, b = ref.split(":", 1)
                (r0, c0), (r1, c1) = parse_ref(a), parse_ref(b)
                sheet.merged.append((min(r0, r1), min(c0, c1), max(r0, r1), max(c0, c1)))
    except ET.ParseError:
        raise InvalidFile("parse_failed", f"This Excel file is damaged (sheet {name!r} can't be read).") from None
    except ValueError:
        raise InvalidFile(
            "parse_failed", f"This Excel file is damaged (sheet {name!r} has a bad cell reference)."
        ) from None
    return sheet


def _cell(
    sheet: Sheet,
    el: ET.Element,
    row: int,
    col: int,
    strings: list[str],
    shared: dict[str, tuple[str, int, int]],
    count: _Count,
) -> None:
    kind = attr(el, "t")
    f_el, v_el = child(el, "f"), child(el, "v")
    raw = _text(child(el, "is")) if kind == "inlineStr" else v_el.text if v_el is not None else None
    formula = None
    if f_el is not None:
        ftype, si = attr(f_el, "t"), attr(f_el, "si")
        formula = f_el.text or None
        if ftype == "shared" and si is not None:
            if formula:
                shared[si] = (formula, row, col)
            elif si in shared:
                text, r0, c0 = shared[si]
                formula = shift_formula(text, row - r0, col - c0)
        elif ftype == "dataTable":
            formula = None  # what-if tables: the saved values are all we can show
    # openpyxl and pandas write formulas with an empty <v>: no saved result. An empty text result is kept.
    has_value = raw is not None and (raw != "" or kind in ("str", "inlineStr", "s"))
    if formula is None and not has_value:
        return
    count.cells += 1
    if count.cells > MAX_CELLS:
        raise InvalidFile("too_large", f"This workbook has more than {MAX_CELLS:,} filled cells; that's the limit.")
    value = _value(raw, kind, strings) if has_value else None
    sheet.cells[(row, col)] = Cell(value, int(attr(el, "s") or 0), formula, has_value)


def read_workbook(path: Path) -> Workbook:
    with open_package(path, "Excel file", ".xlsx") as pkg:
        main = pkg.rels("").get("officeDocument", "")
        ctype = pkg.content_type(main) if main else None
        if ctype in MACRO_TYPES:
            raise InvalidFile("macro_file", "This workbook contains macros (.xlsm). Save it as .xlsx, then upload it.")
        main = pkg.main_part(MAIN_TYPES, "This file is named .xlsx, but it isn't an Excel workbook (.xlsx).")
        book = pkg.read(main)
        if book is None:
            raise InvalidFile("parse_failed", "This Excel file is damaged (its workbook part is missing).")
        rels = pkg.rel_ids(main)
        by_kind = pkg.rels(main)
        strings = _shared_strings(pkg, by_kind.get("sharedStrings"))
        formats = _formats(pkg, by_kind.get("styles"))
        pr = child(book, "workbookPr")
        date1904 = pr is not None and attr(pr, "date1904") in ("1", "true")

        sheets: list[Sheet] = []
        listed_names: list[str] = []  # every <sheet>, chart sheets included: localSheetId counts them
        count = _Count()
        listed = child(book, "sheets")
        for s in children(listed, "sheet") if listed is not None else []:
            listed_names.append(attr(s, "name") or "")
            rid = next((v for k, v in s.attrib.items() if local(k) == "id"), None)
            target = rels.get(rid or "")
            if target is None or target[1] != "worksheet":
                continue  # chart sheets and dialog sheets hold no cells
            state = attr(s, "state") or "visible"
            sheets.append(
                _read_sheet(
                    pkg,
                    target[0],
                    attr(s, "name") or f"Sheet{len(sheets) + 1}",
                    state if state in ("hidden", "veryHidden") else "visible",  # type: ignore[arg-type]
                    strings,
                    count,
                )
            )
        if not sheets:
            raise InvalidFile("no_rows", "This workbook has no worksheets.")

        names: dict[str, str] = {}
        defined = child(book, "definedNames")
        for d in children(defined, "definedName") if defined is not None else []:
            name, text = attr(d, "name") or "", (d.text or "").strip()
            if not name or not text or name.startswith("_xlnm."):
                continue  # print areas and filters
            scope = attr(d, "localSheetId")
            key = name.upper()
            if scope is not None and scope.isdigit() and int(scope) < len(listed_names):
                key = f"{listed_names[int(scope)].upper()}!{key}"
            names[key] = text
    return Workbook(sheets, names, formats, date1904)
