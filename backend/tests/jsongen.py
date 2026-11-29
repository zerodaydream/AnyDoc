"""Deterministic JSON samples for tests, the viewer parity fixtures and the synthetic eval set.

`sample_store()` is a fictional outdoor shop's export (agent-written, no real company): nested settings, opening
hours, a staff list and a product catalogue with one object per line, so gold lines are known without parsing.
Gold answers are computed here with Decimal, independently of the query engine.

Usage (writes the eval document + dataset and the viewer parity fixtures):
  uv run python -m backend.tests.jsongen
"""

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

CATEGORIES = ["Tents", "Footwear", "Packs", "Stoves", "Clothing"]
NAMES = {
    "Tents": ["Ridge 2P Tent", "Summit Dome", "Valley Tarp", "Alpine Bivy"],
    "Footwear": ["Trail Runner", "Peak Boot", "Camp Sandal", "Scree Gaiter"],
    "Packs": ["Daypack 22", "Trek 55", "Hip Pack", "Hydration Vest"],
    "Stoves": ["Pocket Stove", "Twin Burner", "Fuel Canister", "Windscreen"],
    "Clothing": ["Rain Shell", "Down Vest", "Merino Tee", "Fleece Hood"],
}
PRODUCTS = 60
STAFF = [("Mira Okafor", "Manager", 2019), ("Tomas Reyes", "Buyer", 2021), ("Lena Fischer", "Sales", 2023),
         ("Jun Park", "Sales", 2024), ("Ada Byrne", "Repairs", 2020)]  # fmt: skip


@dataclass(slots=True)
class Product:
    sku: str
    name: str
    category: str
    price: Decimal
    stock: int
    line: int  # 1-based line of this product in sample_store()


def products() -> list[Product]:
    out: list[Product] = []
    for i in range(PRODUCTS):
        cat = CATEGORIES[(i * 7) % len(CATEGORIES)]
        name = NAMES[cat][(i * 3) % 4] + (f" {i // 20 + 1}" if i >= 20 else "")
        price = Decimal(9 + (i * 37) % 420) + Decimal((i * 13) % 100) / 100
        out.append(Product(f"KO-{1000 + i * 3}", name, cat, price, (i * 11) % 47, 0))
    return out


def store_lines() -> tuple[list[str], list[Product], dict[str, int]]:
    """The document's lines, the products with their line numbers, and the line of each named fact."""
    ps = products()
    at: dict[str, int] = {}
    lines = [
        "{",
        "  // Exported by the shop system. Comments make this a JSONC file.",
        '  "store": {',
        '    "name": "Kestrel Outfitters",',
        '    "address": {"street": "14 Larch Row", "city": "Fernvale", "postcode": "FV3 9KT"},',
        '    "opening_hours": {',
        '      "weekdays": "09:00-18:00",',
        '      "saturday": "10:00-16:00",',
        '      "sunday": null',
        "    }",
        "  },",
        '  "settings": {"currency": "EUR", "tax_rate": 0.19, "free_shipping_over": 120, "loyalty": true},',
        '  "staff": [',
    ]
    at["name"], at["saturday"], at["sunday"], at["settings"] = 4, 8, 9, 12
    for k, (name, role, since) in enumerate(STAFF):
        comma = "," if k < len(STAFF) - 1 else ""
        lines.append(f'    {{"name": "{name}", "role": "{role}", "since": {since}}}{comma}')
        at[f"staff:{role}:{name}"] = len(lines)
    lines += ["  ],", '  "products": [']
    for k, p in enumerate(ps):
        comma = "," if k < len(ps) - 1 else ""
        obj = {"sku": p.sku, "name": p.name, "category": p.category, "price": float(p.price), "stock": p.stock}
        if k % 9 == 4:
            obj["tags"] = ["sale"]
        lines.append("    " + json.dumps(obj) + comma)
        p.line = len(lines)
    lines += [
        "  ],",
        '  "returns_policy": "Unused items can be returned within 30 days with a receipt. Worn footwear is '
        'exchanged only for manufacturing faults."',
        "}",
    ]
    at["returns"] = len(lines) - 1
    return lines, ps, at


def sample_store() -> bytes:
    return ("\n".join(store_lines()[0]) + "\n").encode()


EDGE_FILES: dict[str, bytes] = {
    "comments.json": b'// top\n{\n  "a": 1, /* inline */ "b": [1, 2,],\n  "c": {"d": "x",},\n}\n',
    "unicode.json": '{"caf\\u00e9": "naïve", "emoji": "\U0001f9ed north", "esc": "tab\\tquote\\"", "k\\u0027": 1}'.encode(),
    "nested.json": b'{"a": {"b": {"c": [[], {}, [1, [2, [3]]]]}}, "two words": true, "": null}',
    "duplicates.json": b'{"x": 1, "x": 2, "y": [ {"x": 3}, {"x": 4} ]}',
    "scalar.json": b"  -12.5e3  \n",
    "bom-crlf.json": b'\xef\xbb\xbf{\r\n  "line": "one",\r\n  "n": [true, false, null]\r\n}\r\n',
    "records.jsonl": b'{"id": 1, "ok": true}\n\n{"id": 2, "ok": false, "tags": ["a"]}\n[1, 2]\n"text"\n',
}  # fmt: skip


def parity_expectations() -> dict[str, Any]:
    from backend.extraction.formats.json.parse import parse
    from backend.extraction.formats.text.decode import decode_text

    out: dict[str, Any] = {}
    for name, data in {**EDGE_FILES, "store.json": sample_store()}.items():
        text, _ = decode_text(data)
        doc = parse(text, lines_mode=name.endswith(".jsonl"))
        out[name] = {
            "syntax": doc.syntax,
            "nodes": [[doc.path(i), n.kind, n.start, n.end, n.parent, n.key] for i, n in enumerate(doc.nodes)],
        }
    return out


def _fmt(d: Decimal) -> list[str]:
    plain = format(d.normalize(), "f")
    return list(dict.fromkeys([plain, f"{d:.2f}"]))


def _spans(lines: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for n in sorted(lines):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return out


def eval_cases() -> list[dict[str, Any]]:
    """Questions with gold answers and gold lines. Table questions carry a reference `gold_plan`."""
    _, ps, at = store_lines()
    all_lines = [[ps[0].line - 1, ps[-1].line + 1]]  # the array, brackets included
    tents = [p for p in ps if p.category == "Tents"]
    cheap = [p for p in ps if p.price < 50]
    footwear = [p for p in ps if p.category == "Footwear"]
    priciest = max(ps, key=lambda p: p.price)
    lowest = min(p.stock for p in ps)
    lookup = ps[14]
    manager = next(s for s in STAFF if s[1] == "Manager")

    def plan(**q: Any) -> dict[str, Any]:
        return {"queries": [{"table": "$.products", **q}]}

    def eq(column: str, value: str) -> dict[str, str]:
        return {"column": column, "op": "equals", "value": value}

    avg = sum((p.price for p in footwear), Decimal(0)) / len(footwear)
    return [
        {"id": "kst-01", "question": "What VAT or tax rate does the store apply?", "answerable": True,
         "gold_lines": [[at["settings"], at["settings"]]], "must_contain": [["0.19", "19%", "19 %"]]},
        {"id": "kst-02", "question": "When is the shop open on Saturdays?", "answerable": True,
         "gold_lines": [[at["saturday"], at["saturday"]]], "must_contain": [["10:00"], ["16:00"]]},
        {"id": "kst-03", "question": "Who is the store manager, and since when?", "answerable": True,
         "gold_lines": [[at[f"staff:Manager:{manager[0]}"]] * 2], "must_contain": [[manager[0]], [str(manager[2])]]},
        {"id": "kst-04", "question": "How many tents are in stock in total?", "answerable": True,
         "gold_lines": _spans([p.line for p in tents]) + all_lines,
         "must_contain": [[str(sum(p.stock for p in tents))]],
         "gold_plan": plan(compute="sum", column="stock", where=[eq("category", "Tents")])},
        {"id": "kst-05", "question": "How many products cost less than 50 euros?", "answerable": True,
         "gold_lines": all_lines, "must_contain": [[str(len(cheap))]],
         "gold_plan": plan(compute="count", where=[{"column": "price", "op": "less_than", "value": "50"}])},
        {"id": "kst-06", "question": "What is the average price of footwear?", "answerable": True,
         "gold_lines": all_lines, "must_contain": [_fmt(avg.quantize(Decimal("0.0001")))],
         "gold_plan": plan(compute="average", column="price", where=[eq("category", "Footwear")])},
        {"id": "kst-07", "question": "Which product is the most expensive?", "answerable": True,
         "gold_lines": all_lines, "must_contain": [[priciest.name]],
         "gold_plan": plan(compute="rows", column="price", order="descending", limit=1)},
        {"id": "kst-08", "question": f"What does the product with SKU {lookup.sku} cost?", "answerable": True,
         "gold_lines": _spans([lookup.line]) + all_lines, "must_contain": [_fmt(lookup.price)],
         "gold_plan": plan(compute="rows", where=[eq("sku", lookup.sku)])},
        {"id": "kst-09", "question": "How many product categories does the catalogue have?", "answerable": True,
         "gold_lines": all_lines, "must_contain": [[str(len({p.category for p in ps}))]],
         "gold_plan": plan(compute="count_distinct", column="category")},
        {"id": "kst-10", "question": "What is the lowest stock level of any product?", "answerable": True,
         "gold_lines": all_lines, "must_contain": [[str(lowest)]],
         "gold_plan": plan(compute="min", column="stock")},
        {"id": "kst-11", "question": "Can worn shoes be returned?", "answerable": True,
         "gold_lines": [[at["returns"], at["returns"]]], "must_contain": [["manufacturing fault"]]},
        {"id": "kst-12", "question": "Is the store open on Sundays?", "answerable": True,
         "gold_lines": [[at["sunday"], at["sunday"]]], "must_contain": [["null", "closed", "not open", "no "]]},
        {"id": "kst-13", "question": "What is the store's phone number?", "answerable": False},
        {"id": "kst-14", "question": "How many tents were sold last month?", "answerable": False},
    ]  # fmt: skip


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    data = sample_store()
    (root / "eval/data/public").mkdir(parents=True, exist_ok=True)
    (root / "eval/data/public/kestrel-store.json").write_bytes(data)
    fixtures = root / "frontend/web/src/viewers/json/fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    for name, raw in {**EDGE_FILES, "store.json": data}.items():
        (fixtures / name).write_bytes(raw)
    (fixtures / "expected.json").write_text(json.dumps(parity_expectations(), indent=1, ensure_ascii=False) + "\n")
    datasets = root / "eval/datasets"
    with (datasets / "kestrel_json_synthetic.jsonl").open("w") as f:
        for case in eval_cases():
            f.write(json.dumps(case) + "\n")
    meta = {
        "synthetic": True,
        "format": "json",
        "note": "Agent-written fictional shop export (JSONC: one comment) and questions, generated by "
        "backend/tests/jsongen.py (deterministic), for the M7 JSON smoke baseline. Gold answers computed with Decimal "
        "in the generator, independently of the query engine. Not a substitute for the owner's evaluation set.",
        "document": {
            "generator": "backend.tests.jsongen:sample_store",
            "filename": "kestrel-store.json",
            "sha256": hashlib.sha256(data).hexdigest(),
        },
        "gold_lines_source": "1-based inclusive line ranges of the file; checked with eval/runners/check_gold.py, "
        "which also runs each case's gold_plan through the query engine",
    }
    (datasets / "kestrel_json_synthetic.meta.json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    main()
