"""XML -> IR blocks (ADR-0010).

1. parse.py reads the text into element, attribute and text nodes with exact spans.
2. layout() walks the tree in document order. Two or more same-name sibling elements that read as records (each has
   attributes or child elements, none holds prose, almost all are short) become one table (extraction/tabular): one
   row per element, one column per attribute (`@id`) and child element name, so they can be cited by cell and
   queried. Everything else becomes path-value lines that read on their own:

       /shop/@version: "2"
       /shop/name: "Kestrel Outdoor"
       /article/section[2]/para[1]: "Paragraph text with its inline markup read as text"

   An element holding prose (text with inline elements) is one unit: its text as a reader sees it.
3. A table cell shows a nested element inline when it is short; a longer one shows "{4 elements}" and its own
   lines (or tables) follow, so nothing is left out.

Pure functions, no DB, no network: runs inside the parsing sandbox.
"""

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits, ExtractResult, IRBlock, XmlLocation
from backend.extraction.formats.text.decode import decode_text
from backend.extraction.formats.xml.locate import locate_xml
from backend.extraction.formats.xml.parse import Doc, parse
from backend.extraction.split import cut
from backend.extraction.tabular.blocks import MAX_CELL_CHARS, profile, table_blocks
from backend.extraction.tabular.table import MAX_COLUMNS, Table, column_names

MAX_BLOCK_CHARS = 1500
MAX_LINE_CHARS = 1200  # longer texts continue on further lines
INLINE_CHARS = 200  # nested elements up to this many source chars show inside a table cell
RECORD_CHARS = 3000  # a record element longer than this in the source is a document part, not a row
# A group is a table when 90% of its members are records: fields (attributes / child elements), short, no prose.
TEXT_KEY = "text()"
PROSE_MIN_CHARS = 400
LONG_TEXT = 200  # a text-only element at least this long reads as prose


def read_doc(path: Path, max_chars: int) -> Doc:
    text, _ = decode_text(path.read_bytes())
    if len(text) > max_chars:
        raise InvalidFile("too_long", f"This file has {len(text):,} characters; the limit is {max_chars:,}.")
    return parse(text)


def _is_ns(doc: Doc, a: int) -> bool:
    name = doc.nodes[a].name or ""
    return name == "xmlns" or name.startswith("xmlns:")


def _has_prose(doc: Doc, e: int) -> bool:
    """Prose anywhere inside: a mixed-content element or a long text run (document parts, not records)."""
    stack = [e]
    while stack:
        i = stack.pop()
        n = doc.nodes[i]
        if n.kind == "text" and len(n.value.strip(" \t\n\r")) >= LONG_TEXT:
            return True
        if n.kind == "element":
            if doc.mixed(i):
                return True
            stack.extend(doc.content(i))
    return False


def _record_like(doc: Doc, e: int) -> bool:
    has_fields = any(
        doc.nodes[c].kind == "element" or (doc.nodes[c].kind == "attribute" and not _is_ns(doc, c))
        for c in doc.nodes[e].children
    )
    return has_fields and doc.nodes[e].end - doc.nodes[e].start <= RECORD_CHARS and not _has_prose(doc, e)


def record_keys(doc: Doc, members: list[int]) -> list[str] | None:
    """Column names (first-seen order) when these same-name siblings read as a table, else None."""
    if len(members) < 2 or sum(1 for e in members if _record_like(doc, e)) < 0.9 * len(members):
        return None
    keys: dict[str, None] = {}
    for e in members:
        for c in doc.nodes[e].children:
            n = doc.nodes[c]
            if n.kind == "attribute" and not _is_ns(doc, c):
                keys.setdefault(f"@{n.name}", None)
            elif n.kind == "element":
                keys.setdefault(str(n.name), None)
            elif n.kind == "text":
                keys.setdefault(TEXT_KEY, None)
    return list(keys) if keys and len(keys) <= MAX_COLUMNS else None


def groups(doc: Doc, i: int) -> list[tuple[list[int], list[str]]]:
    """Same-name child elements of i that read as tables: (members, keys), by first member's position."""
    by_name: dict[str, list[int]] = {}
    for c in doc.elements(i):
        by_name.setdefault(str(doc.nodes[c].name), []).append(c)
    out = []
    for members in by_name.values():
        keys = record_keys(doc, members)
        if keys is not None:
            out.append((members, keys))
    return out


def members_of(doc: Doc, e: int, key: str) -> list[int]:
    """The nodes behind one cell: the attribute, the text runs, or every child element with that name."""
    if key.startswith("@"):
        return [c for c in doc.attrs(e) if doc.nodes[c].name == key[1:]]
    if key == TEXT_KEY:
        return [c for c in doc.content(e) if doc.nodes[c].kind == "text"]
    return [c for c in doc.elements(e) if doc.nodes[c].name == key]


def _own_lines(doc: Doc, m: int) -> bool:
    """A cell's element too long for its cell: its content is listed on its own."""
    n = doc.nodes[m]
    if n.kind != "element":
        return False
    if (doc.elements(m) or doc.attrs(m)) and not doc.mixed(m):
        return bool(n.children) and n.end - n.start > INLINE_CHARS
    return len(doc.text_content(m)) > MAX_CELL_CHARS


def _cell_one(doc: Doc, m: int) -> str:
    n = doc.nodes[m]
    if n.kind == "attribute":
        return " ".join(n.value.split())
    if n.kind == "text":
        return " ".join(n.value.split())
    attrs, elems = doc.attrs(m), doc.elements(m)
    if (attrs or elems) and not doc.mixed(m) and _own_lines(doc, m):
        count = len(elems) or len(attrs)
        unit = "element" if elems else "attribute"
        return f"{{{count:,} {unit}{'' if count == 1 else 's'}}}"
    text = doc.text_content(m)
    if not attrs:
        return text
    pairs = " ".join(f'{doc.nodes[a].name}="{doc.nodes[a].value}"' for a in attrs)
    return f"{text} ({pairs})" if text else pairs


def cell(doc: Doc, nodes: list[int]) -> str:
    return "; ".join(v for v in (_cell_one(doc, m) for m in nodes) if v)


def make_table(doc: Doc, members: list[int], keys: list[str]) -> tuple[Table, list[list[Any]]]:
    """Members as a Table (row 1 = column names, element at position p = row p + 1) + spans for the locator."""
    rows: list[list[str]] = [list(keys)]
    elems: list[list[Any]] = []
    for e in members:
        row, cols = [""] * len(keys), []
        for c, key in enumerate(keys):
            got = members_of(doc, e, key)
            if not got:
                continue
            row[c] = cell(doc, got)
            first, last = doc.span(got[0]), doc.span(got[-1])
            cols.append([c, first[0], last[1], first[2], last[3]])
        rows.append(row)
        elems.append([len(rows), *doc.span(e), cols])
    return Table(rows, 0, column_names(rows, 0)), elems


def group_path(doc: Doc, members: list[int]) -> str:
    """The XPath naming every member: the parent's path + the shared name."""
    return f"{doc.path(doc.nodes[members[0]].parent)}/{doc.nodes[members[0]].name}"


def group_span(doc: Doc, members: list[int]) -> list[int]:
    a, b = doc.span(members[0]), doc.span(members[-1])
    return [a[0], b[1], a[2], b[3]]


Item = tuple[str, int, list[int], list[str]]


def layout(doc: Doc) -> Iterator[Item]:
    """("table", parent, members, keys) and ("value", node, [], []) in document order."""
    stack: list[Item] = [("node", 0, [], [])]
    while stack:
        kind, i, members, keys = stack.pop()
        if kind == "table":
            yield kind, i, members, keys
            spill = [c for e in members for c in doc.elements(e) if _own_lines(doc, c)]
            stack.extend(("node", m, [], []) for m in reversed(spill))
            continue
        for a in doc.attrs(i):
            yield "value", a, [], []
        elems = doc.elements(i)
        if doc.mixed(i) or not elems:
            if doc.content(i) or not doc.attrs(i):
                yield "value", i, [], []
            continue
        first: dict[int, tuple[list[int], list[str]]] = {}
        grouped: set[int] = set()
        for g, k in groups(doc, i):
            first[g[0]] = (g, k)
            grouped.update(g)
        items: list[Item] = []
        for c in elems:
            if c in first:
                items.append(("table", i, *first[c]))
            elif c not in grouped:
                items.append(("node", c, [], []))
        stack.extend(reversed(items))


def tables(doc: Doc) -> list[tuple[list[int], list[str]]]:
    return [(members, keys) for kind, _, members, keys in layout(doc) if kind == "table"]


def _pending(*_: Any) -> XmlLocation:
    return XmlLocation(regions=[], nodes=0)


def finish_table_block(block: IRBlock, group: list[Any], keys: list[str], elems: dict[int, list[Any]]) -> None:
    """Give a table block (row block or query result) the spans of the elements it names, then locate it."""
    fm = block.format_metadata
    rows = {s[2] for s in fm["segments"] if len(s) == 4}
    for g in fm.get("groups") or []:
        rows |= {r for run in g["runs"] for r in run}
    fm.update(layout="table", group=group, keys=keys, elems=[elems[r] for r in sorted(rows) if r in elems])
    block.source_location = locate_xml(block.content, None, fm, 0, len(block.content))


def section(doc: Doc, i: int) -> list[str]:
    """The root's child a node belongs to."""
    chain = [i]
    while doc.nodes[chain[-1]].parent >= 0:
        chain.append(doc.nodes[chain[-1]].parent)
    return [doc.path(chain[-2])] if len(chain) >= 2 else [doc.path(0)]


def value_lines(doc: Doc, i: int) -> list[str]:
    """The lines of one node: `path: "text"`; a long text continues on lines of its own."""
    n, path = doc.nodes[i], doc.path(i)
    s = " ".join(n.value.split()) if n.kind == "attribute" else doc.text_content(i)
    if not s and n.kind == "element":
        return [f"{path}: (empty)"]
    pieces = cut(s, 0, len(s), MAX_LINE_CHARS) if s else [(0, 0)]
    out = []
    for k, (a, b) in enumerate(pieces):
        head = f'{path}: "' if k == 0 else f"{path} (continued): "
        out.append(head + s[a:b] + ('"' if k == len(pieces) - 1 else ""))
    return out


def prose_share(doc: Doc) -> float:
    """Share of the file's text that sits in prose: mixed-content elements or long text-only elements. The viewer
    computes the same number to open prose-heavy files in Reading view."""
    total = prose = 0
    stack = [0]
    while stack:
        i = stack.pop()
        n = doc.nodes[i]
        if n.kind == "text":
            size = len(n.value.strip(" \t\n\r"))
            total += size
            if len(doc.text_content(n.parent)) >= LONG_TEXT:
                prose += size
            continue
        if n.kind == "element" and doc.mixed(i):
            size = len(doc.text_content(i))
            total += size
            prose += size
            continue
        stack.extend(c for c in n.children if doc.nodes[c].kind != "attribute")
    return 0.0 if total < PROSE_MIN_CHARS else prose / total


def extract_xml(path: Path, limits: ExtractLimits) -> ExtractResult:
    doc = read_doc(path, limits.max_chars)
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
                    block_id=f"xml:{nodes[0][3]}:{len(blocks)}:{digest}",
                    ordinal=len(blocks),
                    type="paragraph",
                    content=content,
                    page=None,
                    source_location=locate_xml(content, None, fm, 0, len(content)),
                    format_metadata=fm,
                    section_path=sect,
                )
            )
        content, segments, nodes, sect = "", [], [], []

    for kind, i, members, keys in layout(doc):
        if kind == "table":
            flush()
            table, elems = make_table(doc, members, keys)
            group: list[Any] = [group_path(doc, members), *group_span(doc, members)]
            row_label = (lambda base: lambda r: f"{base}[{r - 1}]: ")(group[0])
            got = table_blocks(
                table, f"xml:t{len(found)}", _pending, first_ordinal=len(blocks), section=[group[0]],
                row_label=row_label,
            )  # fmt: skip
            by_row = {e[0]: e for e in elems}
            for b in got:
                finish_table_block(b, group, keys, by_row)
            blocks += got
            found.append(
                {
                    "path": group[0],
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

    kinds = [n.kind for n in doc.nodes]
    return ExtractResult(
        page_count=None,
        blocks=blocks,
        metadata={
            "root": doc.nodes[0].name,
            "elements": kinds.count("element"),
            "attributes": kinds.count("attribute"),
            "texts": kinds.count("text"),
            "max_depth": doc.max_depth,
            "comments": doc.comments,
            "cdata": doc.cdata,
            "doctype": doc.doctype,
            "line_count": doc.line_count,
            "prose_share": round(prose_share(doc), 3),
            "tables": found,
            "extractor": "xml-own",
        },
    )
