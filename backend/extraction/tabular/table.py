"""A table as rows of display strings, and the format-free rules every tabular format shares (CSV, XLSX sheets).

Rules (the CSV viewer, viewers/csv/csv.ts, mirrors them; checked by a parity fixture):
- Rows are numbered from 1 as the file shows them (CSV records, spreadsheet rows), header and title lines included,
  blank rows included. `rows[i]` is row i + 1; a blank row is [].
- Header: a row is a header when at least half its cells are filled, none is a number, there is at least one more
  row, and no name reappears as a value in its column in the next 50 rows. (Empty and repeated names are allowed:
  pandas writes an empty first name for its index. They become "Column A", "Name (2)".)
  The first row is tried first. When it isn't a header, title lines above the table (blank rows, or rows with fewer
  than 2 or fewer than half of the table's cells filled, at most 10) are skipped and the next row is tried. Those
  title lines are the preamble: kept and shown, but not data rows.
- A column is a number column when at least half its filled cells are numbers (NUMBER_SHARE); computations use the
  numbers and report the other cells they left out.

Pure functions, no DB, no network: runs inside the parsing sandbox.
"""

import re
from dataclasses import dataclass, field

SNIFF_RECORDS = 50
MAX_COLUMNS = 1000
MAX_PREAMBLE = 10
NUMBER_SHARE = 0.5
# A number as people write it in tables: sign, currency, thousands commas, decimals, exponent, percent, (negative).
NUMERIC = re.compile(r"^[-+(]?[$€£¥₹]?(?:[0-9][0-9,]*(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?%?\)?$")
_CURRENCY = re.compile(r"[$€£¥₹]")
ISO_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}")


def has_header(rows: list[list[str]]) -> bool:
    if not rows or not rows[0]:
        return False
    first = [c.strip() for c in rows[0]]
    filled = [c for c in first if c]
    if 2 * len(filled) < len(first) or any(NUMERIC.match(c) for c in filled):
        return False
    body = [r for r in rows[1 : SNIFF_RECORDS + 1] if r]
    if not body:
        return False
    return not any(name and k < len(r) and r[k].strip() == name for k, name in enumerate(first) for r in body)


def _sparse(row: list[str], width: int) -> bool:
    """A title-like row: blank, or too few cells filled to be a header of a table this wide."""
    filled = sum(1 for c in row if c.strip())
    return filled < 2 or 2 * filled < width


def find_header(rows: list[list[str]]) -> int | None:
    """Index of the header row, or None. 0 unless title lines sit above the table (see the module rules)."""
    if has_header(rows):
        return 0
    width = max((len(r) for r in rows[: SNIFF_RECORDS + MAX_PREAMBLE]), default=0)
    if width < 2:
        return None
    i = 0
    while i < min(len(rows), MAX_PREAMBLE) and _sparse(rows[i], width):
        i += 1
    return i if 0 < i < len(rows) and has_header(rows[i:]) else None


def column_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, rem = divmod(i - 1, 26)
        s = chr(65 + rem) + s
    return s


def column_names(rows: list[list[str]], header: int | None) -> list[str]:
    """Names from the header row at index `header` (None: no header), "Column A"... where a name is missing."""
    width = max((len(r) for r in rows), default=0)
    head = rows[header] if header is not None else []
    names: list[str] = []
    seen: dict[str, int] = {}
    for i in range(width):
        base = (" ".join(head[i].split()) if i < len(head) else "") or f"Column {column_letter(i)}"
        seen[base] = seen.get(base, 0) + 1
        names.append(base if seen[base] == 1 else f"{base} ({seen[base]})")
    return names


def to_number(s: str) -> float | None:
    t = s.strip()
    if not t or not NUMERIC.match(t):
        return None
    neg = t.startswith("(") and t.endswith(")")
    t = _CURRENCY.sub("", t.strip("()")).replace(",", "").rstrip("%")
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


def decimals(s: str) -> int:
    """Digits after the decimal point as written ("1,200.50" -> 2), for formatting results like the source."""
    t = s.strip().split("e")[0].split("E")[0]
    return len(t.split(".", 1)[1].rstrip("%)")) if "." in t else 0


@dataclass(slots=True)
class Table:
    rows: list[list[str]]  # rows[i] is row i + 1; a blank row is []
    header_index: int | None  # index in rows of the header row; None: no header
    columns: list[str]
    # Exact numbers behind displayed text, keyed (row, col), in the display's unit (a "12%" cell holds 12.0). A
    # spreadsheet shows "1,235" for 1234.56: computations use the exact value, results keep the shown decimals.
    exact: dict[tuple[int, int], float] = field(default_factory=dict)

    @property
    def header(self) -> bool:
        return self.header_index is not None

    @property
    def header_row(self) -> int | None:
        """Row number of the header (1-based, as the viewer shows it)."""
        return None if self.header_index is None else self.header_index + 1

    def head(self) -> list[str]:
        return self.rows[self.header_index] if self.header_index is not None else []

    def preamble_rows(self) -> list[tuple[int, list[str]]]:
        """(row number, cells) of the non-blank title lines above the header."""
        return [(i + 1, r) for i, r in enumerate(self.rows[: self.header_index or 0]) if r]

    def data_rows(self) -> list[tuple[int, list[str]]]:
        """(row number, cells) of every non-blank row below the header."""
        start = 0 if self.header_index is None else self.header_index + 1
        return [(i + 1, r) for i, r in enumerate(self.rows[start:], start) if r]

    def number(self, row: int, col: int, text: str) -> float | None:
        """The number in a cell (row 1-based, col 0-based) whose display text is `text`, or None."""
        exact = self.exact.get((row, col))
        return exact if exact is not None else to_number(text)

    def number_column(self, col: int) -> bool:
        """Enough filled data cells of the column are numbers to compute with (the rest are reported, not used)."""
        cells = [(n, v) for n, r in self.data_rows() if col < len(r) and (v := r[col].strip())]
        return bool(cells) and sum(1 for n, v in cells if self.number(n, col, v) is not None) >= NUMBER_SHARE * len(
            cells
        )


def make_table(rows: list[list[str]], exact: dict[tuple[int, int], float] | None = None) -> Table:
    """Find the header and name the columns of rows that a format module has read."""
    header = find_header(rows)
    return Table(rows, header, column_names(rows, header), exact or {})
