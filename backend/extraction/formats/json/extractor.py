"""JSON / JSON Lines -> IR blocks (ADR-0008).

1. parse.py reads the text into nodes with exact spans (comments and trailing commas tolerated in .json).
2. layout() walks the tree in document order. An array of 2+ objects is a table (extraction/tabular): one row per
   element, one column per member name, so it can be cited by cell and queried over every element. Everything else
   becomes path-value lines that read on their own:

       $.server.host: "localhost"
       $.server.port: 8080

3. A table cell shows a nested object/array inline when it is short; a longer one shows "{12 keys}" and its own
   values follow as lines (or tables) of their own, so nothing is left out. Null and missing members are empty cells.

Pure functions, no DB, no network: runs inside the parsing sandbox.
"""

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits, ExtractResult, IRBlock, JsonLocation
from backend.extraction.formats.json.locate import locate_json
from backend.extraction.formats.json.parse import Doc, parse
from backend.extraction.formats.text.decode import decode_text
from backend.extraction.split import cut
from backend.extraction.tabular.blocks import MAX_CELL_CHARS, profile, table_blocks
from backend.extraction.tabular.table import MAX_COLUMNS, Table, column_names

MAX_BLOCK_CHARS = 1500
MAX_LINE_CHARS = 1200  # longer strings continue on further lines
INLINE_CHARS = 200  # nested values up to this long show inside a table cell
CONTAINERS = ("object", "array")


def read_doc(path: Path, max_chars: int, lines_mode: bool) -> Doc:
    text, _ = decode_text(path.read_bytes())
    if len(text) > max_chars:
        raise InvalidFile("too_long", f"This file has {len(text):,} characters; the limit is {max_chars:,}.")
    return parse(text, lines_mode=lines_mode)


def table_keys(doc: Doc, i: int) -> list[str] | None:
    """Member names (first-seen order) when node i is an array of 2+ objects that reads as a table, else None."""
    n = doc.nodes[i]
    if n.kind != "array" or len(n.children) < 2 or any(doc.nodes[c].kind != "object" for c in n.children):
        return None
    keys: dict[str, None] = {}
    for c in n.children:
        for m in doc.nodes[c].children:
            keys.setdefault(doc.nodes[m].key or "", None)
    return list(keys) if keys and len(keys) <= MAX_COLUMNS else None


def _own_lines(doc: Doc, m: int) -> bool:
    """A table member too long for its cell: its values are listed on their own."""
    n = doc.nodes[m]
    if n.kind in CONTAINERS:
        return bool(n.children) and n.end - n.start > INLINE_CHARS
    return n.kind == "string" and len(" ".join(n.value.split())) > MAX_CELL_CHARS


def layout(doc: Doc) -> Iterator[tuple[str, int, list[str]]]:
    """("table", node, keys) and ("value", node, []) in document order."""
    stack = [0]
    while stack:
        i = stack.pop()
        n = doc.nodes[i]
        if n.kind not in CONTAINERS or not n.children:
            yield "value", i, []
            continue
        keys = table_keys(doc, i)
        if keys is None:
            stack.extend(reversed(n.children))
            continue
        yield "table", i, keys
        stack.extend(reversed([m for e in n.children for m in doc.nodes[e].children if _own_lines(doc, m)]))


def tables(doc: Doc) -> list[tuple[int, list[str]]]:
    return [(i, keys) for kind, i, keys in layout(doc) if kind == "table"]


def cell(doc: Doc, m: int) -> str:
    n = doc.nodes[m]
    if n.kind == "null":
        return ""
    if n.kind not in CONTAINERS:
        return n.value
    if _own_lines(doc, m):
        count = len(n.children)
        return f"{{{count:,} keys}}" if n.kind == "object" else f"[{count:,} items]"
    return " ".join(doc.text[n.start : n.end].split())


def make_table(doc: Doc, i: int, keys: list[str]) -> tuple[Table, list[list[Any]]]:
    """The array as a Table (row 1 = member names, element k = row k + 2) + each element's spans for the locator."""
    col = {k: c for c, k in enumerate(keys)}
    rows: list[list[str]] = [list(keys)]
    elems: list[list[Any]] = []
    for e in doc.nodes[i].children:
        members: dict[int, int] = {}
        for m in doc.nodes[e].children:
            members[col[doc.nodes[m].key or ""]] = m  # a duplicate key: the last one wins in the table
        row = [""] * len(keys)
        for c, m in members.items():
            row[c] = cell(doc, m)
        rows.append(row)
        elems.append([len(rows), *doc.span(e), [[c, *doc.span(m)] for c, m in sorted(members.items())]])
    return Table(rows, 0, column_names(rows, 0)), elems


def _pending(*_: Any) -> JsonLocation:
    return JsonLocation(regions=[], nodes=0)


def finish_table_block(block: IRBlock, array: list[Any], keys: list[str], elems: dict[int, list[Any]]) -> None:
    """Give a table block (row block or query result) the spans of the elements it names, then locate it."""
    fm = block.format_metadata
    rows = {s[2] for s in fm["segments"] if len(s) == 4}
    for g in fm.get("groups") or []:
        rows |= {r for run in g["runs"] for r in run}
    fm.update(layout="table", array=array, keys=keys, elems=[elems[r] for r in sorted(rows) if r in elems])
    block.source_location = locate_json(block.content, None, fm, 0, len(block.content))


def section(doc: Doc, i: int) -> list[str]:
    """The top-level member (or JSON Lines record) a value belongs to."""
    chain = [i]
    while doc.nodes[chain[-1]].parent >= 0:
        chain.append(doc.nodes[chain[-1]].parent)
    return [doc.path(chain[-2])] if len(chain) >= 2 else ["$"]


def value_lines(doc: Doc, i: int) -> list[str]:
    """The lines of one value: `path: value`; a long string continues on lines of its own."""
    n, path = doc.nodes[i], doc.path(i)
    if n.kind == "object":
        return [f"{path}: {{}}"]
    if n.kind == "array":
        return [f"{path}: []"]
    if n.kind != "string":
        return [f"{path}: {n.value}"]
    s = " ".join(n.value.split())
    pieces = cut(s, 0, len(s), MAX_LINE_CHARS) if s else [(0, 0)]
    out = []
    for k, (a, b) in enumerate(pieces):
        head = f'{path}: "' if k == 0 else f"{path} (continued): "
        out.append(head + s[a:b] + ('"' if k == len(pieces) - 1 else ""))
    return out


def extract_json(path: Path, limits: ExtractLimits, lines_mode: bool) -> ExtractResult:
    doc = read_doc(path, limits.max_chars, lines_mode)
    blocks: list[IRBlock] = []
    content, segments, nodes, sect = "", [], [], []  # type: ignore[var-annotated]
    found: list[dict[str, Any]] = []

    def flush() -> None:
        nonlocal content, segments, nodes, sect
        if content:
            fm: dict[str, Any] = {"layout": "nodes", "nodes": nodes, "segments": segments}
            digest = hashlib.sha1(content.encode(), usedforsecurity=False).hexdigest()[:8]
            blocks.append(
                IRBlock(
                    block_id=f"json:{nodes[0][3]}:{len(blocks)}:{digest}",
                    ordinal=len(blocks),
                    type="paragraph",
                    content=content,
                    page=None,
                    source_location=locate_json(content, None, fm, 0, len(content)),
                    format_metadata=fm,
                    section_path=sect,
                )
            )
        content, segments, nodes, sect = "", [], [], []

    for kind, i, keys in layout(doc):
        if kind == "table":
            flush()
            table, elems = make_table(doc, i, keys)
            array: list[Any] = [doc.path(i), *doc.span(i)]
            row_label = (lambda base: lambda r: f"{base}[{r - 2}]: ")(array[0])
            got = table_blocks(
                table, f"json:t{len(found)}", _pending, first_ordinal=len(blocks), section=[array[0]],
                row_label=row_label,
            )  # fmt: skip
            by_row = {e[0]: e for e in elems}
            for b in got:
                finish_table_block(b, array, keys, by_row)
            blocks += got
            found.append(
                {
                    "path": array[0],
                    "data_rows": len(table.data_rows()),
                    "column_count": len(table.columns),
                    "columns": profile(table),
                }
            )
            continue
        lines = value_lines(doc, i)
        size = sum(len(x) + 1 for x in lines)
        if content and len(content) + size > MAX_BLOCK_CHARS:
            flush()
        if not content:
            sect = section(doc, i)
        nodes.append([doc.path(i), *doc.span(i)])
        for line in lines:
            at = len(content) + (1 if content else 0)
            segments.append([at, at + len(line), len(nodes) - 1])
            content += ("\n" if content else "") + line
    flush()

    root = doc.nodes[0]
    return ExtractResult(
        page_count=None,
        blocks=blocks,
        metadata={
            "syntax": doc.syntax,
            "root": "records" if lines_mode else root.kind,
            "records": len(root.children) if lines_mode else None,
            "values": len(doc.nodes) - (1 if lines_mode else 0),
            "max_depth": doc.max_depth,
            "comments": doc.comments,
            "trailing_commas": doc.trailing_commas,
            "duplicate_keys": doc.duplicate_keys,
            "line_count": doc.line_count,
            "tables": found,
            "extractor": "json-own",
        },
    )
