"""CSV -> rows of cells. Shared by extraction and table queries; the viewer (viewers/csv/csv.ts) mirrors it exactly.

Rules (identical in both languages, checked by a parity fixture):
- Bytes decode like TXT (formats/text/decode.py): BOM -> UTF-8 -> Windows-1252, newlines normalised to "\\n".
- Tokenising (RFC 4180, as Python's csv module reads it with strict=False): a field that starts with `"` is quoted;
  `""` inside it is one quote; text after the closing quote up to the delimiter is kept (`"ab"c` -> `abc`). A quote
  inside an unquoted field is literal. A blank line is an empty record. Unlike the csv module, a quote that is never
  closed fails the file instead of swallowing the rest of it.
- Delimiter: the candidate (`,` tab `;` `|`) whose first 50 records agree best on one field count of 2 or more.
- Rows are records, numbered from 1. Header, title lines and number columns: extraction/tabular/table.py.

Pure functions, no DB, no network: runs inside the parsing sandbox.
"""

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from backend.core.errors import InvalidFile
from backend.extraction.formats.text.decode import decode_text
from backend.extraction.tabular.table import MAX_COLUMNS, SNIFF_RECORDS, Table, make_table

DELIMITERS = (",", "\t", ";", "|")
SNIFF_CHARS = 65536
_QUOTED = re.compile(r'"([^"]*(?:""[^"]*)*)"')


def parse(text: str, delimiter: str, *, partial: bool = False) -> list[list[str]]:
    """Records of `text`. `partial`: the text is a cut-off sample, so an unclosed quote just ends it."""
    unquoted = re.compile(f"[^{re.escape(delimiter)}\\n]*")
    rows: list[list[str]] = []
    row: list[str] = []
    i, n = 0, len(text)
    while i < n:
        quoted = text[i] == '"'
        if quoted:
            m = _QUOTED.match(text, i)
            if m is None:
                if partial:
                    return rows
                raise InvalidFile(
                    "malformed_csv",
                    f"A quoted value in row {len(rows) + 1:,} is never closed, so the rows after it can't be read.",
                )
            value = m.group(1).replace('""', '"')
            i = m.end()
        else:
            value = ""
        rest = unquoted.match(text, i)
        assert rest is not None  # matches the empty string at worst
        value += rest.group()
        i = rest.end()
        row.append(value)
        if i < n and text[i] == delimiter:
            i += 1
            if i == n:  # "a,b," at the very end: the record ends with an empty field
                row.append("")
            continue
        rows.append([] if len(row) == 1 and not quoted and not row[0] else row)
        row = []
        i += 1  # past the "\n"; a final newline adds no record
    if row:  # the text ended right after a delimiter
        rows.append(row)
    return rows


def sniff(text: str) -> str:
    sample = text[:SNIFF_CHARS]
    cut = len(text) > SNIFF_CHARS
    best, best_score = ",", (0.0, 0)
    for d in DELIMITERS:
        recs = parse(sample, d, partial=True)
        if cut:
            recs = recs[:-1]  # the last record may be cut off
        recs = [r for r in recs if r][:SNIFF_RECORDS]
        if not recs:
            continue
        counts = Counter(len(r) for r in recs)
        mode = max(counts, key=lambda w: (counts[w], w))
        if mode < 2:
            continue
        score = (counts[mode] / len(recs), mode)
        if score > best_score:
            best, best_score = d, score
    return best


@dataclass(slots=True)
class CsvFile:
    table: Table
    delimiter: str
    encoding: str


def read_table(path: Path, max_chars: int) -> CsvFile:
    text, encoding = decode_text(path.read_bytes())
    if len(text) > max_chars:
        raise InvalidFile("too_long", f"This file has {len(text):,} characters; the limit is {max_chars:,}.")
    delimiter = sniff(text)
    table = make_table(parse(text, delimiter))
    if len(table.columns) > MAX_COLUMNS:
        raise InvalidFile("too_wide", f"This file has {len(table.columns):,} columns; the limit is {MAX_COLUMNS:,}.")
    if not table.data_rows():
        raise InvalidFile("no_rows", "This CSV file has no data rows.")
    return CsvFile(table, delimiter, encoding)
