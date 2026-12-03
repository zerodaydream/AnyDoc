"""Deterministic XLSX files for tests, viewer fixtures and the synthetic eval set, written with stdlib zipfile.

`sample_workbook()` is a fictional garden-supply shop's 2026 sales workbook (agent-written, no real company):
- "Sales": a merged title, a header on row 3, 60 invoices; Revenue is a shared formula `=E4*F4` with results saved
  (as Excel saves them); dates, currency and percent formats; a hidden "Unit Cost" column and a hidden row.
- "Summary": formulas with NO saved results (as openpyxl/pandas write them): SUMIF/SUMIFS per region, shares,
  totals, a defined name, INDEX/MATCH, and TODAY() (which EveryDoc must refuse to compute).
- "Notes": a hidden sheet with the assumptions (the revenue target the defined name points at).
Gold answers are computed here with Decimal, independently of the formula engine and the query engine.

Usage (writes the eval document, dataset and the viewer fixture):
  uv run python -m backend.tests.xlsxgen
"""

import gzip
import hashlib
import io
import json
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

Value = str | float | int | bool | None

# Number formats by style index (cellXfs order below).
GENERAL, DATE, MONEY, PERCENT, PERCENT1, THOUSANDS = range(6)
_FORMATS = {
    DATE: (164, "d-mmm-yyyy"),
    MONEY: (7, None),
    PERCENT: (9, None),
    PERCENT1: (165, "0.0%"),
    THOUSANDS: (3, None),
}


@dataclass
class XCell:
    value: Value = None
    style: int = GENERAL
    formula: str | None = None  # without "="
    cached: bool = True  # write the value as the formula's saved result
    shared: tuple[int, str | None] | None = None  # (si, ref of the shared range on the defining cell)


@dataclass
class XSheet:
    name: str
    cells: dict[str, XCell] = field(default_factory=dict)
    state: str = "visible"
    merged: list[str] = field(default_factory=list)
    hidden_rows: set[int] = field(default_factory=set)
    hidden_cols: set[int] = field(default_factory=set)  # 1-based column numbers
    widths: dict[int, float] = field(default_factory=dict)  # 1-based column -> characters

    def set(self, ref: str, value: Value = None, style: int = GENERAL, **kw: Any) -> None:
        self.cells[ref] = XCell(value, style, **kw)


def _split(ref: str) -> tuple[int, int]:
    letters = "".join(ch for ch in ref if ch.isalpha())
    col = 0
    for ch in letters:
        col = col * 26 + ord(ch) - 64
    return int(ref[len(letters) :]), col


def _sheet_xml(sheet: XSheet, strings: dict[str, int]) -> str:
    rows: dict[int, list[tuple[int, str, XCell]]] = {}
    for ref, cell in sheet.cells.items():
        r, c = _split(ref)
        rows.setdefault(r, []).append((c, ref, cell))
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>']
    out.append('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">')
    if sheet.widths or sheet.hidden_cols:
        out.append("<cols>")
        for c in sorted(set(sheet.widths) | sheet.hidden_cols):
            hidden = ' hidden="1"' if c in sheet.hidden_cols else ""
            out.append(f'<col min="{c}" max="{c}" width="{sheet.widths.get(c, 9.0)}" customWidth="1"{hidden}/>')
        out.append("</cols>")
    out.append("<sheetData>")
    for r in sorted(rows | {h: [] for h in sheet.hidden_rows}):
        hidden = ' hidden="1"' if r in sheet.hidden_rows else ""
        out.append(f'<row r="{r}"{hidden}>')
        for _, ref, cell in sorted(rows.get(r, [])):
            attrs = f' r="{ref}"' + (f' s="{cell.style}"' if cell.style else "")
            v = cell.value
            f = ""
            if cell.formula is not None or cell.shared is not None:
                if cell.shared is not None:
                    si, span = cell.shared
                    ref_attr = f' ref="{span}"' if span else ""
                    f = f'<f t="shared" si="{si}"{ref_attr}>{escape(cell.formula or "")}</f>'
                    if not span:
                        f = f'<f t="shared" si="{si}"/>'
                else:
                    f = f"<f>{escape(cell.formula or '')}</f>"
                if not cell.cached:
                    out.append(f"<c{attrs}>{f}<v></v></c>")  # openpyxl style: no saved result
                    continue
            if isinstance(v, bool):
                out.append(f'<c{attrs} t="b">{f}<v>{int(v)}</v></c>')
            elif isinstance(v, (int, float)):
                out.append(f"<c{attrs}>{f}<v>{v!r}</v></c>")
            elif isinstance(v, str):
                if f:
                    out.append(f'<c{attrs} t="str">{f}<v>{escape(v)}</v></c>')
                else:
                    idx = strings.setdefault(v, len(strings))
                    out.append(f'<c{attrs} t="s"><v>{idx}</v></c>')
            else:
                out.append(f"<c{attrs}>{f}</c>")
        out.append("</row>")
    out.append("</sheetData>")
    if sheet.merged:
        out.append(f'<mergeCells count="{len(sheet.merged)}">')
        out += [f'<mergeCell ref="{m}"/>' for m in sheet.merged]
        out.append("</mergeCells>")
    out.append("</worksheet>")
    return "".join(out)


def build(sheets: list[XSheet], names: dict[str, str] | None = None, macro: bool = False) -> bytes:
    """An .xlsx package (deterministic bytes: fixed timestamps)."""
    strings: dict[str, int] = {}
    parts = {f"xl/worksheets/sheet{i + 1}.xml": _sheet_xml(s, strings) for i, s in enumerate(sheets)}
    main = (
        "application/vnd.ms-excel.sheet.macroEnabled.main+xml"
        if macro
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
    )
    ws = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
    types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/xl/workbook.xml" ContentType="{main}"/>'
        + "".join(f'<Override PartName="/{p}" ContentType="{ws}"/>' for p in parts)
        + '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.sharedStrings+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.styles+xml"/></Types>'
    )
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    )
    book_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{i + 1}" Type="{rel}/worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
            for i in range(len(sheets))
        )
        + f'<Relationship Id="rId{len(sheets) + 1}" Type="{rel}/sharedStrings" Target="sharedStrings.xml"/>'
        f'<Relationship Id="rId{len(sheets) + 2}" Type="{rel}/styles" Target="styles.xml"/></Relationships>'
    )
    defined = ""
    if names:
        defined = (
            "<definedNames>"
            + "".join(f'<definedName name="{n}">{escape(t)}</definedName>' for n, t in names.items())
            + "</definedNames>"
        )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="{rel}">'
        "<sheets>"
        + "".join(
            f'<sheet name="{escape(s.name)}" sheetId="{i + 1}"'
            + (f' state="{s.state}"' if s.state != "visible" else "")
            + f' r:id="rId{i + 1}"/>'
            for i, s in enumerate(sheets)
        )
        + f"</sheets>{defined}</workbook>"
    )
    custom = [(fid, code) for fid, code in _FORMATS.values() if code]
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<numFmts count="{len(custom)}">'
        + "".join(f'<numFmt numFmtId="{fid}" formatCode="{escape(code)}"/>' for fid, code in custom)
        + '</numFmts><cellXfs count="6"><xf numFmtId="0"/>'
        + "".join(f'<xf numFmtId="{_FORMATS[s][0]}" applyNumberFormat="1"/>' for s in range(1, 6))
        + "</cellXfs></styleSheet>"
    )
    shared = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(strings)}">'
        + "".join(f'<si><t xml:space="preserve">{escape(s)}</t></si>' for s in strings)
        + "</sst>"
    )
    files = {
        "[Content_Types].xml": types,
        "_rels/.rels": root_rels,
        "xl/workbook.xml": workbook,
        "xl/_rels/workbook.xml.rels": book_rels,
        "xl/styles.xml": styles,
        "xl/sharedStrings.xml": shared,
        **parts,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, text)
    return buf.getvalue()


# --- the sample workbook --------------------------------------------------------------------------------------------

REGIONS = ["North", "South", "East", "West"]
PRODUCTS = [
    ("Rain Barrel", "79.50", "41.00"),
    ("Compost Bin", "112.00", "60.25"),
    ("Hose Reel", "54.99", "23.10"),
    ("Pruning Shears", "28.75", "11.40"),
    ("Raised Bed Kit", "189.00", "97.80"),
    ("Seed Starter Tray", "12.49", "4.95"),
]
DISCOUNTS = ["0", "0.05", "0.1"]
INVOICES = 60
FIRST_ROW = 4  # header on row 3
HIDDEN_ROW = 20
TARGET = Decimal("25000")
START = date(2026, 1, 5)


class _Lcg:
    def __init__(self, seed: int) -> None:
        self.x = seed

    def next(self) -> int:
        self.x = (self.x * 1103515245 + 12345) % 2**31
        return self.x >> 16  # the low bits of an LCG cycle quickly


@dataclass(frozen=True)
class Invoice:
    row: int
    invoice: str
    day: date
    region: str
    product: str
    units: int
    price: Decimal
    cost: Decimal
    discount: Decimal

    @property
    def revenue(self) -> Decimal:
        return self.units * self.price


def invoices() -> list[Invoice]:
    rng = _Lcg(2026)
    out = []
    for k in range(INVOICES):
        name, price, cost = PRODUCTS[rng.next() % len(PRODUCTS)]
        out.append(
            Invoice(
                row=FIRST_ROW + k,
                invoice=f"INV-{1001 + k}",
                day=START + timedelta(days=3 * k),
                region=REGIONS[rng.next() % len(REGIONS)],
                product=name,
                units=1 + rng.next() % 12,
                price=Decimal(price),
                cost=Decimal(cost),
                discount=Decimal(DISCOUNTS[rng.next() % len(DISCOUNTS)]),
            )
        )
    return out


def _serial(d: date) -> int:
    return (d - date(1899, 12, 30)).days


def _excel_float(d: Decimal) -> float:
    return float(d)


def sample_workbook() -> bytes:
    data = invoices()
    last = FIRST_ROW + INVOICES - 1
    sales = XSheet("Sales", widths={1: 11, 2: 12, 3: 8, 4: 18, 5: 7, 6: 10, 7: 11, 8: 9, 9: 9})
    sales.set("A1", "Fernleaf Garden Supply - 2026 Sales")
    sales.merged.append("A1:I1")
    for col, name in zip("ABCDEFGHI", ["Invoice", "Date", "Region", "Product", "Units", "Unit Price", "Revenue",
                                       "Discount", "Unit Cost"], strict=True):  # fmt: skip
        sales.set(f"{col}3", name)
    sales.hidden_cols.add(9)
    sales.hidden_rows.add(HIDDEN_ROW)
    for inv in data:
        r = inv.row
        sales.set(f"A{r}", inv.invoice)
        sales.set(f"B{r}", _serial(inv.day), DATE)
        sales.set(f"C{r}", inv.region)
        sales.set(f"D{r}", inv.product)
        sales.set(f"E{r}", inv.units)
        sales.set(f"F{r}", _excel_float(inv.price), MONEY)
        span = f"G{FIRST_ROW}:G{last}" if r == FIRST_ROW else None
        sales.set(
            f"G{r}",
            _excel_float(inv.revenue),
            MONEY,
            formula=f"E{r}*F{r}" if r == FIRST_ROW else None,
            shared=(0, span),
        )
        sales.set(f"H{r}", _excel_float(inv.discount), PERCENT)
        sales.set(f"I{r}", _excel_float(inv.cost), MONEY)

    summary = XSheet("Summary", widths={1: 16, 2: 12, 3: 8, 4: 8})
    summary.set("A1", "Regional summary")
    summary.merged.append("A1:D1")
    for col, name in zip("ABCD", ["Region", "Revenue", "Units", "Share"], strict=True):
        summary.set(f"{col}3", name)
    rng = f"$C${FIRST_ROW}:$C${last}"
    for k, region in enumerate(REGIONS):
        r = 4 + k
        summary.set(f"A{r}", region)
        summary.set(f"B{r}", None, MONEY, formula=f"SUMIF(Sales!{rng},A{r},Sales!$G${FIRST_ROW}:$G${last})",
                    cached=False)  # fmt: skip
        summary.set(f"C{r}", None, THOUSANDS, formula=f"SUMIFS(Sales!$E${FIRST_ROW}:$E${last},Sales!{rng},A{r})",
                    cached=False)  # fmt: skip
        summary.set(f"D{r}", None, PERCENT1, formula=f"B{r}/$B$8", cached=False)
    summary.set("A8", "Total")
    summary.set("B8", None, MONEY, formula="SUM(B4:B7)", cached=False)
    summary.set("C8", None, THOUSANDS, formula="SUM(C4:C7)", cached=False)
    summary.set("D8", None, PERCENT1, formula="SUM(D4:D7)", cached=False)
    summary.set("A10", "Target")
    summary.set("B10", None, MONEY, formula="Target", cached=False)
    summary.set("A11", "Versus target")
    summary.set("B11", None, PERCENT1, formula="B8/B10-1", cached=False)
    summary.set("A12", "Report date")
    summary.set("B12", None, DATE, formula="TODAY()", cached=False)
    summary.set("A13", "Top invoice product")
    summary.set(
        "B13",
        None,
        formula=f"INDEX(Sales!$D${FIRST_ROW}:$D${last},MATCH(MAX(Sales!$G${FIRST_ROW}:$G${last}),"
        f"Sales!$G${FIRST_ROW}:$G${last},0))",
        cached=False,
    )

    notes = XSheet("Notes", state="hidden", widths={1: 30, 2: 14})
    notes.set("A1", "Assumption")
    notes.set("B1", "Value")
    notes.set("A2", "Annual revenue target")
    notes.set("B2", _excel_float(TARGET), MONEY)
    notes.set("A3", "Prices exclude VAT")
    notes.set("B3", "Yes")
    notes.set("A4", "Target approved by")
    notes.set("B4", "Board, January 2026")
    return build([sales, summary, notes], {"Target": "Notes!$B$2"})


# --- gold answers ---------------------------------------------------------------------------------------------------


def money(d: Decimal) -> str:
    return f"{d.quantize(Decimal('0.01'), ROUND_HALF_UP):,}"


def gold() -> dict[str, Any]:
    """Every number the workbook's computed cells should show, from Decimal arithmetic on the generated data."""
    data = invoices()
    by_region = {r: sum((i.revenue for i in data if i.region == r), Decimal(0)) for r in REGIONS}
    units = {r: sum(i.units for i in data if i.region == r) for r in REGIONS}
    total = sum(by_region.values(), Decimal(0))
    top = max(data, key=lambda i: (i.revenue, -i.row))
    return {
        "revenue": by_region,
        "units": units,
        "total": total,
        "share": {r: (by_region[r] / total * 100).quantize(Decimal("0.1"), ROUND_HALF_UP) for r in REGIONS},
        "versus": ((total / TARGET - 1) * 100).quantize(Decimal("0.1"), ROUND_HALF_UP),
        "top": top,
    }


def _runs(rows: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for n in sorted(set(rows)):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return out


def eval_cases() -> list[dict[str, Any]]:
    data = invoices()
    g = gold()

    def plan(sheet: str, **q: Any) -> dict[str, Any]:
        return {"queries": [{"sheet": sheet, **q}]}

    def eq(column: str, value: str) -> dict[str, str]:
        return {"column": column, "op": "equals", "value": value}

    def sales_rows(pred: Any) -> dict[str, list[list[int]]]:
        return {"Sales": [[1, 1], [3, 3], *_runs([i.row for i in data if pred(i)])]}

    west = [i for i in data if i.region == "West"]
    hose = [i for i in data if i.product == "Hose Reel"]
    barrel = [i for i in data if i.product == "Rain Barrel"]
    inv12 = next(i for i in data if i.invoice == "INV-1012")
    bin_ = next(i for i in data if i.product == "Compost Bin")
    most = max(REGIONS, key=lambda r: g["units"][r])
    avg_barrel = (Decimal(sum(i.units for i in barrel)) / len(barrel)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    top = g["top"]
    cases: list[dict[str, Any]] = [
        {
            "id": "fern-01",
            "question": "What was the total revenue in the West region?",
            "gold_rows": sales_rows(lambda i: i.region == "West"),
            "must_contain": [[money(g["revenue"]["West"]), str(g["revenue"]["West"])]],
            "gold_plan": plan("Sales", compute="sum", column="Revenue", where=[eq("Region", "West")]),
        },
        {
            "id": "fern-02",
            "question": "How many invoices came from the North region?",
            "gold_rows": sales_rows(lambda i: i.region == "North"),
            "must_contain": [[str(sum(1 for i in data if i.region == "North"))]],
            "gold_plan": plan("Sales", compute="count", where=[eq("Region", "North")]),
        },
        {
            "id": "fern-03",
            "question": "How many Hose Reels were sold in total?",
            "gold_rows": sales_rows(lambda i: i.product == "Hose Reel"),
            "must_contain": [[str(sum(i.units for i in hose))]],
            "gold_plan": plan("Sales", compute="sum", column="Units", where=[eq("Product", "Hose Reel")]),
        },
        {
            "id": "fern-04",
            "question": "On average, how many units were on a Rain Barrel invoice?",
            "gold_rows": sales_rows(lambda i: i.product == "Rain Barrel"),
            "must_contain": [[str(avg_barrel), str(avg_barrel.normalize())]],
            "gold_plan": plan("Sales", compute="average", column="Units", where=[eq("Product", "Rain Barrel")]),
        },
        {
            "id": "fern-05",
            "question": "Which invoice had the highest revenue?",
            "gold_rows": {"Sales": [[1, 1], [3, 3], [top.row, top.row]]},
            "must_contain": [[top.invoice]],
            "gold_plan": plan("Sales", compute="rows", column="Revenue", order="descending", limit=1),
        },
        {
            "id": "fern-06",
            "question": "What is the unit price of a Compost Bin?",
            "gold_rows": sales_rows(lambda i: i.product == "Compost Bin"),
            "must_contain": [[money(bin_.price)]],
            "gold_plan": plan("Sales", compute="rows", where=[eq("Product", "Compost Bin")], limit=3),
        },
        {
            "id": "fern-07",
            "question": "What discount was given on invoice INV-1012?",
            "gold_rows": {"Sales": [[1, 1], [3, 3], [inv12.row, inv12.row]]},
            "must_contain": [[f"{int(inv12.discount * 100)}%"]],
            "gold_plan": plan("Sales", compute="rows", where=[eq("Invoice", "INV-1012")]),
        },
        {
            "id": "fern-08",
            "question": "Which region sold the most units?",
            "gold_rows": {"Sales": [[1, 1], [3, 3], *_runs([i.row for i in data])]},
            "must_contain": [[most]],
            "gold_plan": plan("Sales", compute="sum", column="Units", group_by=["Region"], order="descending", limit=1),
        },
        {
            "id": "fern-09",
            "question": "What share of total revenue came from the East region?",
            "gold_rows": {"Summary": [[1, 1], [3, 3], [6, 6]]},
            "must_contain": [[f"{g['share']['East']}%"]],
            "gold_plan": plan("Summary", compute="rows", where=[eq("Region", "East")]),
        },
        {
            "id": "fern-10",
            "question": "What is the annual revenue target?",
            "gold_rows": {"Notes": [[1, 2], [4, 4]]},
            "must_contain": [[money(TARGET)]],
            "gold_plan": plan(
                "Notes", compute="rows", where=[{"column": "Assumption", "op": "contains", "value": "target"}]
            ),  # fmt: skip
        },
        {
            "id": "fern-11",
            "question": "What was the total revenue across all regions?",
            "gold_rows": {"Summary": [[1, 1], [3, 3], [8, 8]]},
            "must_contain": [[money(g["total"])]],
            "gold_plan": plan("Summary", compute="rows", where=[eq("Region", "Total")]),
        },
        {
            "id": "fern-12",
            "question": "Do the prices in the workbook include VAT?",
            "gold_rows": {"Notes": [[1, 1], [3, 3]]},
            "must_contain": [["exclude"]],
            "gold_plan": plan(
                "Notes", compute="rows", where=[{"column": "Assumption", "op": "contains", "value": "VAT"}]
            ),  # fmt: skip
        },
        {
            "id": "fern-13",
            "question": "How far above or below the target is total revenue?",
            "gold_rows": {"Summary": [[1, 1], [3, 3], [8, 11]]},
            "must_contain": [[f"{g['versus']}%"]],
            "gold_plan": plan("Summary", compute="rows", where=[eq("Region", "Versus target")]),
        },
    ]
    for c in cases:
        c["answerable"] = True
    cases += [
        {"id": "fern-u1", "question": "Who manages the West region store?", "answerable": False},
        {"id": "fern-u2", "question": "What was the revenue target for 2027?", "answerable": False},
    ]
    assert len(west) > 0
    return cases


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    data = sample_workbook()
    eval_dir = root / "eval" / "datasets"
    (root / "eval" / "data" / "public").mkdir(parents=True, exist_ok=True)
    (root / "eval" / "data" / "public" / "fernleaf-sales.xlsx").write_bytes(data)
    with (eval_dir / "fernleaf_xlsx_synthetic.jsonl").open("w") as f:
        for case in eval_cases():
            f.write(json.dumps(case) + "\n")
    meta = {
        "synthetic": True,
        "format": "xlsx",
        "note": "Agent-written fictional sales workbook and questions, generated by backend/tests/xlsxgen.py "
        "(deterministic), for the M6 XLSX smoke baseline. Saved formula results on Sales, unsaved ones on Summary "
        "(computed by EveryDoc), a hidden Notes sheet. Gold answers computed with Decimal in the generator, "
        "independently of the formula and query engines. Not a substitute for the owner's evaluation set.",
        "document": {
            "generator": "backend.tests.xlsxgen:sample_workbook",
            "filename": "fernleaf-sales.xlsx",
            "sha256": hashlib.sha256(data).hexdigest(),
        },
        "gold_rows_source": "sheet name -> 1-based inclusive spreadsheet row ranges (header and title rows included); "
        "checked "
        "with eval/runners/check_gold.py, which runs each case's gold_plan through the query engine",
    }
    (eval_dir / "fernleaf_xlsx_synthetic.meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    # The viewer reads renditions, not the workbook: its fixtures are this workbook's renditions, unzipped.
    fixtures = root / "frontend" / "web" / "src" / "viewers" / "xlsx" / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    for name, blob in renditions(data).items():
        (fixtures / name).write_bytes(gzip.decompress(blob))
    print(f"wrote {len(eval_cases())} cases; sha256 {hashlib.sha256(data).hexdigest()}")


def renditions(data: bytes) -> dict[str, bytes]:
    import tempfile

    from backend.document_ir.models import ExtractLimits
    from backend.extraction.formats.xlsx.extractor import extract_xlsx

    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "book.xlsx"
        path.write_bytes(data)
        return extract_xlsx(path, ExtractLimits(max_pages=500, max_chars=2_000_000)).renditions


if __name__ == "__main__":
    main()
