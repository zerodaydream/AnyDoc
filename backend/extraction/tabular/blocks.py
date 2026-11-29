"""Table -> IR blocks: runs of rows, each block led by the column names so it reads on its own.

    Columns: Region | Amount | Date
    Row 2: West | 120.50 | 2026-01-03

Every cell's span is recorded (`[start, end, row, col]`), so a quote maps to exact cells. The "Row 2:" prefix is
ours, not the file's: it lets answers name rows, and it maps to the whole row. Cell text is shown with inner
newlines and runs of spaces collapsed (the quote matcher normalises whitespace anyway); cells longer than
MAX_CELL_CHARS are cut in the block (documented limitation). Totals, counts and other computations don't come from
these blocks but from table queries over the whole file (query.py).

Title lines above the header (the preamble, see table.py) become one block of their own, filled cells only:

    Row 1: EU Region eCTD Validation Criteria Version 7.1 February 2018

A format module may add lines of its own under a row (`notes`), e.g. a spreadsheet's formulas; their segments say
which cell they belong to, like the cell's own text.
"""

import hashlib
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from backend.document_ir.models import IRBlock
from backend.extraction.tabular.table import ISO_DATE, Table

MAX_BLOCK_CHARS = 1500
MAX_BLOCK_ROWS = 40
MAX_CELL_CHARS = 1000
EXAMPLES = 3

Locate = Callable[[str, int | None, dict[str, Any], int, int], BaseModel]
# Extra lines under a row: row number -> [(text, [(start, end, col), ...])] with offsets into the text.
Notes = dict[int, list[tuple[str, list[tuple[int, int, int]]]]]


def cell_text(value: str) -> str:
    t = " ".join(value.split())
    return t if len(t) <= MAX_CELL_CHARS else t[:MAX_CELL_CHARS] + "…"


def add_line(content: str, segments: list[list[int]], prefix: str, cells: list[tuple[int, int, str]]) -> str:
    """Append `prefix` + cells joined by " | " as a new line; record each cell's span. cells: (row, col, text)."""
    line = prefix
    base = len(content) + (1 if content else 0)
    for k, (row, col, text) in enumerate(cells):
        if k:
            line += " | "
        if text:
            segments.append([base + len(line), base + len(line) + len(text), row, col])
        line += text
    return content + ("\n" if content else "") + line


def add_note(content: str, segments: list[list[int]], row: int, text: str, spans: list[tuple[int, int, int]]) -> str:
    base = len(content) + (1 if content else 0)
    segments += [[base + a, base + b, row, col] for a, b, col in spans]
    return content + ("\n" if content else "") + text


def header_line(table: Table, segments: list[list[int]], content: str = "") -> str:
    """ "Columns: ..." with the header cells mapped to the header row (synthetic names like "Column C" map to
    nothing)."""
    real = {k for k, v in enumerate(table.head()) if v.strip()}
    row = table.header_row or 0
    n = len(segments)
    content = add_line(content, segments, "Columns: ", [(row, k, cell_text(c)) for k, c in enumerate(table.columns)])
    segments[n:] = [s for s in segments[n:] if s[3] in real]
    return content


def row_cells(row_no: int, cells: list[str]) -> list[tuple[int, int, str]]:
    return [(row_no, k, cell_text(v)) for k, v in enumerate(cells)]


def profile(table: Table) -> list[dict[str, Any]]:
    """Per column: type, how many cells are filled, distinct values, examples (+ min/max for numbers, and how many
    filled cells aren't numbers, with a few of them, so the planner knows a sum will leave them out)."""
    data = table.data_rows()
    out: list[dict[str, Any]] = []
    for k, name in enumerate(table.columns):
        cells = [(n, v) for n, r in data if k < len(r) and (v := r[k].strip())]
        values = [v for _, v in cells]
        nums = [x for n, v in cells if (x := table.number(n, k, v)) is not None]
        col: dict[str, Any] = {"name": name, "filled": len(values), "distinct": len(set(values))}
        if nums and table.number_column(k):
            col.update(type="number", min=min(nums), max=max(nums))
            others = [v for n, v in cells if table.number(n, k, v) is None]
            if others:
                col["not_numbers"] = len(others)
                col["not_number_examples"] = [cell_text(v)[:40] for v in dict.fromkeys(others)][:EXAMPLES]
        elif values and sum(1 for v in values if ISO_DATE.match(v)) >= 0.9 * len(values):
            col.update(type="date", min=min(values), max=max(values))
        else:
            col["type"] = "text"
        col["examples"] = [cell_text(v)[:40] for v in dict.fromkeys(values)][:EXAMPLES]
        out.append(col)
    return out


def table_blocks(
    table: Table,
    id_prefix: str,
    locate: Locate,
    meta: dict[str, Any] | None = None,
    notes: Notes | None = None,
    first_ordinal: int = 0,
    section: list[str] | None = None,
    row_label: Callable[[int], str] = lambda n: f"Row {n}: ",
) -> list[IRBlock]:
    """Blocks for one table. `meta` is copied into every block's format_metadata (e.g. the sheet), next to the
    segments and column names the locator reads. `row_label` writes each line's prefix ("Row 12: ")."""
    names = table.columns
    notes = notes or {}
    blocks: list[IRBlock] = []
    content, first, count = "", 0, 0
    segments: list[list[int]] = []

    def flush() -> None:
        nonlocal content, segments, count
        if count:
            m: dict[str, Any] = {**(meta or {}), "segments": segments, "columns": names}
            digest = hashlib.sha1(content.encode(), usedforsecurity=False).hexdigest()[:8]
            ordinal = first_ordinal + len(blocks)
            blocks.append(
                IRBlock(
                    block_id=f"{id_prefix}:{first}:{ordinal}:{digest}",
                    ordinal=ordinal,
                    type="table",
                    content=content,
                    page=None,
                    source_location=locate(content, None, m, 0, len(content)),
                    format_metadata=m,
                    section_path=section or [],
                )
            )
        content, segments, count = "", [], 0

    def add_notes(row_no: int) -> None:
        nonlocal content
        for text, spans in notes.get(row_no, []):
            content = add_note(content, segments, row_no, text, spans)

    for row_no, cells in table.preamble_rows():
        if not count:
            first = row_no
        filled = [(row_no, k, cell_text(v)) for k, v in enumerate(cells) if v.strip()]
        if filled:
            content = add_line(content, segments, row_label(row_no), filled)
            add_notes(row_no)
            count += 1
    flush()

    for row_no, cells in table.data_rows():
        if not any(c.strip() for c in cells):  # ",,," carries nothing to quote
            continue
        line_cells = row_cells(row_no, cells)
        size = sum(len(t) + 3 for _, _, t in line_cells) + 12 + sum(len(t) + 1 for t, _ in notes.get(row_no, []))
        if count and (count >= MAX_BLOCK_ROWS or len(content) + size > MAX_BLOCK_CHARS):
            flush()
        if not count:
            first = row_no
            content = header_line(table, segments)
        content = add_line(content, segments, row_label(row_no), line_cells)
        add_notes(row_no)
        count += 1
    flush()
    return blocks
