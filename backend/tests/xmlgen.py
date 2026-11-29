"""Deterministic XML samples for tests, the viewer parity fixtures and the synthetic eval set.

`sample_catalogue()` is a fictional seed merchant's export (agent-written, no real company): settings as attributes,
a contact block, staff, one <seed> record per line and a returns policy written as prose with inline markup.
`sample_article()` is a short prose document (DocBook-like) for the Reading view. Gold answers are computed here
with Decimal, independently of the query engine.

Usage (writes the eval document + dataset and the viewer parity fixtures):
  uv run python -m backend.tests.xmlgen
"""

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

CATEGORIES = ["Vegetables", "Herbs", "Flowers", "Grains", "Fruit"]
NAMES = {
    "Vegetables": ["Purple Kale", "Snow Pea", "Golden Beet", "Long Leek"],
    "Herbs": ["Lemon Thyme", "Thai Basil", "Flat Parsley", "Garlic Chive"],
    "Flowers": ["Velvet Zinnia", "Sun Marigold", "Night Phlox", "Blue Cornflower"],
    "Grains": ["Red Quinoa", "Hulless Oat", "Black Amaranth", "Spelt"],
    "Fruit": ["Alpine Strawberry", "Ground Cherry", "Melon Mini", "Cape Gooseberry"],
}
SEEDS = 48
STAFF = [("Odile Varga", "Owner", 2016), ("Kwame Mensah", "Grower", 2019), ("Ines Duarte", "Packing", 2022)]


@dataclass(slots=True)
class Seed:
    sku: str
    name: str
    category: str
    price: Decimal
    stock: int
    organic: bool
    line: int  # 1-based line of this record in sample_catalogue()


def seeds() -> list[Seed]:
    out: list[Seed] = []
    for i in range(SEEDS):
        cat = CATEGORIES[(i * 3) % len(CATEGORIES)]
        name = NAMES[cat][(i * 5) % 4] + (f" {i // 20 + 1}" if i >= 20 else "")
        price = Decimal(2 + (i * 17) % 23) + Decimal((i * 29) % 100) / 100
        out.append(Seed(f"WS-{200 + i * 7}", name, cat, price, (i * 13) % 61, i % 3 != 1, 0))
    return out


def catalogue_lines() -> tuple[list[str], list[Seed], dict[str, int]]:
    """The document's lines, the seeds with their line numbers, and the line of each named fact."""
    ss = seeds()
    at: dict[str, int] = {}
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!-- Exported by the Wrenfield shop system. -->",
        '<catalogue xmlns:w="urn:example:wrenfield" version="3" exported="2026-11-02">',
        '  <shop name="Wrenfield Seed Co." currency="EUR" vat_rate="0.07" min_order="15"/>',
        "  <contact>",
        "    <street>2 Hollow Lane</street>",
        "    <town>Brackenmoor</town>",
        '    <hours day="weekdays">08:30-17:00</hours>',
        '    <hours day="saturday">09:00-13:00</hours>',
        "  </contact>",
        "  <staff>",
    ]
    at["shop"], at["saturday"] = 4, 9
    for name, role, since in STAFF:
        lines.append(f'    <person role="{role}" since="{since}">{name}</person>')
        at[f"staff:{role}"] = len(lines)
    lines += ["  </staff>", "  <seeds>"]
    for s in ss:
        org = ' organic="yes"' if s.organic else ""
        lines.append(
            f'    <seed sku="{s.sku}"{org}><name>{s.name}</name><category>{s.category}</category>'
            f"<price>{s.price}</price><stock>{s.stock}</stock></seed>"
        )
        s.line = len(lines)
    lines += [
        "  </seeds>",
        "  <policy>",
        "    <p>Unopened packets can be returned within <b>60 days</b> for a full refund.",
        "    Opened packets are replaced only when fewer than <em>half</em> of the seeds germinate &amp; you",
        "    send a photo of the tray.</p>",
        "  </policy>",
        "</catalogue>",
    ]
    at["policy"] = len(lines) - 4
    return lines, ss, at


def sample_catalogue() -> bytes:
    return ("\n".join(catalogue_lines()[0]) + "\n").encode()


def sample_article() -> bytes:
    return b"""<?xml version="1.0"?>
<article>
  <title>Saving Seed from Open-Pollinated Plants</title>
  <section id="why">
    <title>Why save seed</title>
    <para>Saving seed lets a garden <emphasis>adapt</emphasis> to its own soil and weather. Over a few seasons the
    plants that do best in your conditions contribute most of the next generation, and the variety slowly becomes
    yours.</para>
    <para>It also keeps varieties alive that no catalogue sells any more, which matters for
    <link href="https://example.org/diversity">crop diversity</link>.</para>
  </section>
  <section id="how">
    <title>How to start</title>
    <para>Begin with self-pollinating crops such as beans, peas and lettuce. They rarely cross, so the seed grows
    true to type without isolation distances.</para>
    <note><para>Let the pods dry <emphasis>on the plant</emphasis> before you pick them.</para></note>
  </section>
</article>
"""


EDGE_FILES: dict[str, bytes] = {
    "entities.xml": b'<r a="x &amp; y&#10;z" b=\'q "s"\'>caf&#xE9; &lt;tag&gt; &#128512;<![CDATA[ <raw> ]]></r>',
    "mixed.xml": b"<p>Hello <b>big</b> <i>world</i>, ok<!-- c -->.<br/>end</p>",
    "namespaces.xml": b'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:m="urn:m"><m:entry m:id="1"/><entry/>'
    b"<entry><title>T</title></entry></feed>",
    "prolog.xml": b'\xef\xbb\xbf<?xml version="1.0"?>\r\n<!DOCTYPE note SYSTEM "note.dtd">\r\n<!-- top -->\r\n'
    b"<note>\r\n  <to>Ann</to>\r\n  <body>  spaced   text </body>\r\n</note>\r\n<?pi after?>\r\n",
    "empty.xml": b"<root/>",
    "unicode.xml": '<données ville="Zürich"><ligne>naïve 🧭 north</ligne><ligne/></données>'.encode(),
}


def parity_expectations() -> dict[str, Any]:
    from backend.extraction.formats.text.decode import decode_text
    from backend.extraction.formats.xml.extractor import prose_share
    from backend.extraction.formats.xml.parse import parse

    out: dict[str, Any] = {}
    files = {**EDGE_FILES, "catalogue.xml": sample_catalogue(), "article.xml": sample_article()}
    for name, data in files.items():
        text, _ = decode_text(data)
        doc = parse(text)
        out[name] = {
            "prose_share": round(prose_share(doc), 3),
            "nodes": [
                [doc.path(i), n.kind, n.start, n.end, n.parent, n.name, n.value] for i, n in enumerate(doc.nodes)
            ],
            "texts": {doc.path(i): doc.text_content(i) for i, n in enumerate(doc.nodes) if n.kind == "element"},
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
    _, ss, at = catalogue_lines()
    all_lines = [[ss[0].line - 1, ss[-1].line + 1]]  # the <seeds> element, its tags included
    herbs = [s for s in ss if s.category == "Herbs"]
    cheap = [s for s in ss if s.price < 5]
    flowers = [s for s in ss if s.category == "Flowers"]
    priciest = max(ss, key=lambda s: s.price)
    organic = [s for s in ss if s.organic]
    lookup = ss[17]
    owner = STAFF[0]

    def plan(**q: Any) -> dict[str, Any]:
        return {"queries": [{"table": "/catalogue/seeds/seed", **q}]}

    def eq(column: str, value: str) -> dict[str, str]:
        return {"column": column, "op": "equals", "value": value}

    avg = sum((s.price for s in flowers), Decimal(0)) / len(flowers)
    return [
        {"id": "wsc-01", "question": "What VAT rate does the shop charge?", "answerable": True,
         "gold_lines": [[at["shop"], at["shop"]]], "must_contain": [["0.07", "7%", "7 %"]]},
        {"id": "wsc-02", "question": "When is the shop open on Saturdays?", "answerable": True,
         "gold_lines": [[at["saturday"], at["saturday"]]], "must_contain": [["09:00"], ["13:00"]]},
        {"id": "wsc-03", "question": "Who owns the shop, and since when?", "answerable": True,
         "gold_lines": [[at["staff:Owner"]] * 2], "must_contain": [[owner[0]], [str(owner[2])]]},
        {"id": "wsc-04", "question": "How many herb seed packets are in stock in total?", "answerable": True,
         "gold_lines": _spans([s.line for s in herbs]) + all_lines,
         "must_contain": [[str(sum(s.stock for s in herbs))]],
         "gold_plan": plan(compute="sum", column="stock", where=[eq("category", "Herbs")])},
        {"id": "wsc-05", "question": "How many seeds cost less than 5 euros?", "answerable": True,
         "gold_lines": all_lines, "must_contain": [[str(len(cheap))]],
         "gold_plan": plan(compute="count", where=[{"column": "price", "op": "less_than", "value": "5"}])},
        {"id": "wsc-06", "question": "What is the average price of flower seeds?", "answerable": True,
         "gold_lines": all_lines, "must_contain": [_fmt(avg.quantize(Decimal("0.0001")))],
         "gold_plan": plan(compute="average", column="price", where=[eq("category", "Flowers")])},
        {"id": "wsc-07", "question": "Which seed is the most expensive?", "answerable": True,
         "gold_lines": all_lines, "must_contain": [[priciest.name]],
         "gold_plan": plan(compute="rows", column="price", order="descending", limit=1)},
        {"id": "wsc-08", "question": f"What does the seed with SKU {lookup.sku} cost?", "answerable": True,
         "gold_lines": _spans([lookup.line]) + all_lines, "must_contain": [_fmt(lookup.price)],
         "gold_plan": plan(compute="rows", where=[eq("@sku", lookup.sku)])},
        {"id": "wsc-09", "question": "How many seeds are organic?", "answerable": True,
         "gold_lines": all_lines, "must_contain": [[str(len(organic))]],
         "gold_plan": plan(compute="count", where=[eq("@organic", "yes")])},
        {"id": "wsc-10", "question": "What is the minimum order value?", "answerable": True,
         "gold_lines": [[at["shop"], at["shop"]]], "must_contain": [["15"]]},
        {"id": "wsc-11", "question": "Can opened seed packets be returned?", "answerable": True,
         "gold_lines": [[at["policy"], at["policy"] + 2]], "must_contain": [["half"], ["germinate"]]},
        {"id": "wsc-12", "question": "Which town is the shop in?", "answerable": True,
         "gold_lines": [[7, 7]], "must_contain": [["Brackenmoor"]]},
        {"id": "wsc-13", "question": "What is the shop's phone number?", "answerable": False},
        {"id": "wsc-14", "question": "How many packets of kale were sold last year?", "answerable": False},
    ]  # fmt: skip


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    data = sample_catalogue()
    (root / "eval/data/public").mkdir(parents=True, exist_ok=True)
    (root / "eval/data/public/wrenfield-catalogue.xml").write_bytes(data)
    fixtures = root / "frontend/web/src/viewers/xml/fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    for name, raw in {**EDGE_FILES, "catalogue.xml": data, "article.xml": sample_article()}.items():
        (fixtures / name).write_bytes(raw)
    (fixtures / "expected.json").write_text(json.dumps(parity_expectations(), indent=1, ensure_ascii=False) + "\n")
    datasets = root / "eval/datasets"
    with (datasets / "wrenfield_xml_synthetic.jsonl").open("w") as f:
        for case in eval_cases():
            f.write(json.dumps(case) + "\n")
    meta = {
        "synthetic": True,
        "format": "xml",
        "note": "Agent-written fictional seed merchant export and questions, generated by backend/tests/xmlgen.py "
        "(deterministic), for the M8 XML smoke baseline. Gold answers computed with Decimal in the generator, "
        "independently of the query engine. Not a substitute for the owner's evaluation set.",
        "document": {
            "generator": "backend.tests.xmlgen:sample_catalogue",
            "filename": "wrenfield-catalogue.xml",
            "sha256": hashlib.sha256(data).hexdigest(),
        },
        "gold_lines_source": "1-based inclusive line ranges of the file; checked with eval/runners/check_gold.py, "
        "which also runs each case's gold_plan through the query engine",
    }
    (datasets / "wrenfield_xml_synthetic.meta.json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    main()
