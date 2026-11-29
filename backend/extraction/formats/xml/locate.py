"""Map a verified char span of an XML block to the nodes behind it, from the IR only (ADR-0010).

Two block layouts (`format_metadata["layout"]`):
- "nodes": path-value lines. `nodes` = [[path, char_start, char_end, line_start, line_end], ...]; segments
  `[content_start, content_end, node]`.
- "table": same-name sibling elements read as a table (extraction/tabular). `group` = [path, cs, ce, ls, le];
  `elems` = [[row, cs, ce, ls, le, [[col, cs, ce, ls, le], ...]], ...] where row = position + 1 (row 1 is the
  header); segments are tabular's: `[start, end, row, col]` cells and `[start, end, group]` computed lines.
"""

import re
from typing import Any

from backend.document_ir.models import XmlLocation, XmlRegion

MAX_REGIONS = 300
_RANGE = re.compile(r"\[position\(\)>=(\d+) and position\(\)<=(\d+)\]")


def _hits(content: str, segments: list[list[Any]], start: int, end: int) -> list[list[Any]]:
    hits = [s for s in segments if max(s[0], start) < min(s[1], end)]
    if hits or not segments:
        return hits
    a = content.rfind("\n", 0, max(0, start)) + 1  # a span on a separator: take its line
    b = content.find("\n", start)
    b = len(content) if b < 0 else b
    return [s for s in segments if a <= s[0] < b] or [min(segments, key=lambda s: abs(s[0] - start))]


def _region(path: str, span: list[int], keys: list[str] | None = None) -> XmlRegion:
    return XmlRegion(
        path=path, char_start=span[0], char_end=span[1], line_start=span[2], line_end=span[3], keys=keys or []
    )


def _table(content: str, fm: dict[str, Any], start: int, end: int) -> tuple[list[XmlRegion], int, bool]:
    base, *group_span = fm["group"]
    names: list[str] = fm["keys"]
    elems = {e[0]: e for e in fm.get("elems") or []}
    by_row: dict[int, set[int]] = {}
    regions: list[XmlRegion] = []
    nodes, truncated = 0, False
    for s in _hits(content, fm["segments"], start, end):
        if len(s) == 4:
            by_row.setdefault(s[2], set()).add(s[3])
            continue
        g = fm["groups"][s[2]]
        truncated = truncated or bool(g.get("truncated"))
        keys = [names[c] for c in g["cols"] if c < len(names)]
        keys = [] if len(keys) == len(names) else keys
        for a, b in g["runs"]:
            ea, eb = elems.get(a), elems.get(b)
            if ea is None or eb is None:
                continue
            sel = f"[{a - 1}]" if a == b else f"[position()>={a - 1} and position()<={b - 1}]"
            step = f"/{keys[0]}" if len(keys) == 1 else ""
            regions.append(_region(base + sel + step, [ea[1], eb[2], ea[3], eb[4]], keys))
            nodes += (b - a + 1) * max(1, len(keys))
    for row, cols in sorted(by_row.items()):
        e = elems.get(row)
        if e is None:
            continue
        members = {c[0]: c for c in e[5]}
        if members and set(members) <= cols:
            regions.append(_region(f"{base}[{row - 1}]", e[1:5]))
            nodes += 1
            continue
        for c in sorted(cols & set(members)):
            regions.append(_region(f"{base}[{row - 1}]/{names[c]}", members[c][1:5]))
            nodes += 1
    if not regions and 1 in by_row:  # only the "Columns:" line was quoted: the whole group
        regions, nodes = [_region(base, group_span)], 1
    return regions, nodes, truncated


def locate_xml(content: str, page: int | None, format_metadata: dict[str, Any], start: int, end: int) -> XmlLocation:
    fm = format_metadata
    if fm.get("layout") == "table":
        regions, nodes, truncated = _table(content, fm, start, end)
    else:
        table: list[list[Any]] = fm.get("nodes") or []
        picked = sorted({s[2] for s in _hits(content, fm.get("segments") or [], start, end)})
        regions = [_region(table[i][0], table[i][1:5]) for i in picked]
        nodes, truncated = len(regions), False
    unique = list({(r.char_start, r.char_end, tuple(r.keys)): r for r in regions}.values())
    if len(unique) > MAX_REGIONS:
        unique, truncated = unique[:MAX_REGIONS], True
    return XmlLocation(regions=unique, nodes=nodes, truncated=truncated)


def label_xml(location: dict[str, Any]) -> str:
    """The XPath of the node ("/shop/orders/order[3]/total"); a run reads "order[3–51]"; several places: the first
    and how many more."""
    regions = location["regions"]
    if not regions:
        return "XML"
    first = _RANGE.sub(lambda m: f"[{m.group(1)}–{m.group(2)}]", regions[0]["path"])
    if len(first) > 80:
        first = first[:38] + "…" + first[-38:]
    if location.get("truncated"):
        return f"{first} and more"
    return first if len(regions) == 1 else f"{first} and {len(regions) - 1:,} more"
