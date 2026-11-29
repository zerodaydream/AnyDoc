"""XML: parsing with exact spans, safety refusals, detection, blocks, locations, table queries, feature flags."""

import json
from pathlib import Path
from typing import Any

import pytest

from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits
from backend.extraction.formats.xml.extractor import extract_xml, prose_share
from backend.extraction.formats.xml.handler import XmlHandler
from backend.extraction.formats.xml.parse import MAX_DEPTH, parse
from backend.extraction.formats.xml.query import XML_QUERIES, run_plan
from backend.extraction.registry import describe, detect, locate
from backend.extraction.sandbox import run_sandboxed
from backend.extraction.tabular.query import COMPUTED_SECTION
from backend.grounding.validator import EvidenceBlock, validate_segment
from backend.tests.xmlgen import (
    EDGE_FILES,
    catalogue_lines,
    eval_cases,
    parity_expectations,
    sample_article,
    sample_catalogue,
)

LIMITS = ExtractLimits(max_pages=500, max_chars=2_000_000)
ROOT = Path(__file__).resolve().parents[2]
XML = XmlHandler()


def _write(tmp_path: Path, data: bytes | str, name: str = "t.xml") -> Path:
    p = tmp_path / name
    p.write_bytes(data.encode() if isinstance(data, str) else data)
    return p


@pytest.fixture
def catalogue(tmp_path: Path) -> Path:
    return _write(tmp_path, sample_catalogue(), "catalogue.xml")


# --- parsing ---------------------------------------------------------------------------------------------------


def test_spans_paths_and_values() -> None:
    text = EDGE_FILES["entities.xml"].decode()
    doc = parse(text)
    got = {doc.path(i): (n.kind, text[n.start : n.end], n.value) for i, n in enumerate(doc.nodes)}
    assert got["/r/@a"] == ("attribute", 'a="x &amp; y&#10;z"', "x & y\nz")  # a reference keeps its newline
    assert got["/r/@b"][2] == 'q "s"'
    assert got["/r/text()"][2] == "café <tag> 😀 <raw> "
    assert got["/r"][1] == text


def test_text_runs_mixed_content_and_positions() -> None:
    doc = parse(EDGE_FILES["mixed.xml"].decode())
    assert [doc.path(i) for i in range(len(doc.nodes))] == [
        "/p", "/p/text()[1]", "/p/b", "/p/b/text()", "/p/i", "/p/i/text()", "/p/text()[2]", "/p/text()[3]",
        "/p/br", "/p/text()[4]",
    ]  # fmt: skip
    assert doc.mixed(0) and doc.text_content(0) == "Hello big world, ok.end"


def test_whitespace_attributes_and_prolog() -> None:
    text = EDGE_FILES["prolog.xml"].decode("utf-8-sig").replace("\r\n", "\n")
    doc = parse(text)
    assert doc.doctype and doc.comments == 1
    body = next(i for i, n in enumerate(doc.nodes) if n.name == "body")
    run = doc.nodes[doc.nodes[body].children[0]]
    assert text[run.start : run.end] == "spaced   text" and run.value == "  spaced   text "
    assert doc.text_content(body) == "spaced text"
    attr = parse('<a b="x\ty\nz"/>').nodes[1]
    assert attr.value == "x y z"  # literal whitespace in attributes is normalised


def test_namespaced_names_are_kept_as_written() -> None:
    doc = parse(EDGE_FILES["namespaces.xml"].decode())
    paths = [doc.path(i) for i in range(len(doc.nodes))]
    assert "/feed/m:entry/@m:id" in paths and "/feed/entry[1]" in paths and "/feed/entry[2]/title" in paths


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("<a>", "the file ends before </a>"),
        ("<a></b>", "expected </a>"),
        ("<a x=1/>", "attribute values must be in quotes"),
        ('<a x="1" x="2"/>', "the attribute x appears twice"),
        ("<a>&nbsp;</a>", "the entity &nbsp; isn't defined"),
        ("<a>AT&T</a>", "a '&' that doesn't start a valid reference"),
        ("<a>&#0;</a>", "a character reference to a character XML doesn't allow"),
        ('<a x="<"/>', "'<' inside an attribute value"),
        ("<a/><b/>", "more content after the root element"),
        ("text", "expected the root element"),
        ("<a><!-- open</a>", "a comment is never closed"),
        ("<a><![CDATA[x</a>", "a CDATA section is never closed"),
        ('<a/>\n<?xml version="1.0"?>', "the XML declaration must be at the very start"),
        ("<a><!ELEMENT x ANY></a>", "a declaration inside an element"),
        ("<a b='1'c='2'/>", "expected whitespace, '>' or '/>'"),
    ],
)
def test_malformed_xml_names_line_and_column(text: str, message: str) -> None:
    with pytest.raises(InvalidFile) as e:
        parse(text)
    assert e.value.code == "malformed_xml" and message in e.value.message and "line " in e.value.message


def test_error_position_is_the_problem() -> None:
    with pytest.raises(InvalidFile) as e:
        parse("<a>\n  <b>1</b>\n  <c>2</d>\n</a>")
    assert "(line 3, column 7)" in e.value.message


def test_entity_declarations_are_refused_and_never_expanded() -> None:
    bombs = [
        '<!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><l>&b;</l>',  # billion laughs
        '<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>',  # external entity (XXE)
        '<!DOCTYPE r [<!ENTITY % p SYSTEM "http://example.invalid/x.dtd"> %p;]><r/>',  # parameter entity
    ]
    for text in bombs:
        with pytest.raises(InvalidFile) as e:
            parse(text)
        assert e.value.code == "dtd_entities"
    doc = parse('<!DOCTYPE r SYSTEM "http://example.invalid/r.dtd" [<!ELEMENT r ANY>]><r>ok</r>')
    assert doc.doctype and doc.text_content(0) == "ok"  # an external DTD is skipped, never fetched


def test_empty_deep_and_huge() -> None:
    for text in ("", "  \n<!-- only a comment -->\n"):
        with pytest.raises(InvalidFile) as e:
            parse(text)
        assert e.value.code == "empty"
    with pytest.raises(InvalidFile) as e:
        parse("<a>" * (MAX_DEPTH + 1) + "</a>" * (MAX_DEPTH + 1))
    assert e.value.code == "too_deep"
    assert parse("<a>" * MAX_DEPTH + "</a>" * MAX_DEPTH).max_depth == MAX_DEPTH


def test_parity_fixtures_are_current() -> None:
    fixtures = ROOT / "frontend/web/src/viewers/xml/fixtures"
    assert json.loads((fixtures / "expected.json").read_text()) == json.loads(json.dumps(parity_expectations()))
    files = {**EDGE_FILES, "catalogue.xml": sample_catalogue(), "article.xml": sample_article()}
    for name, data in files.items():
        assert (fixtures / name).read_bytes() == data, f"{name}: run `uv run python -m backend.tests.xmlgen`"


# --- detection -------------------------------------------------------------------------------------------------


def test_detection() -> None:
    for name in ("a.xml", "a.xsd", "a.xsl", "feed.rss", "feed.atom", "track.gpx", "map.kml", "Info.plist"):
        assert detect(name, b'<?xml version="1.0"?><r/>').name == "xml"
    assert detect("a.xml", b"\xef\xbb\xbf\n  <r/>").name == "xml"
    for name, head in (("a.xml", b"bplist00\x00\x01"), ("a.xml", b'{"a": 1}'), ("a.plist", b"\x89PNG\r\n\x1a\n")):
        with pytest.raises(InvalidFile) as e:
            detect(name, head)
        assert e.value.code == "type_mismatch"
    for name in ("logo.svg", "page.xhtml"):  # owner decision: not XML uploads
        with pytest.raises(InvalidFile) as e:
            detect(name, b"<svg/>")
        assert e.value.code == "unsupported_format"


def test_enabled_features_turn_formats_off(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings
    from backend.extraction.registry import enabled_handlers, supported, unknown_features

    s = get_settings()
    monkeypatch.setattr(s, "enabled_features", {"xml": False, "pdf": True, "jsn": False})
    assert "xml" not in [h.name for h in enabled_handlers()] and "XML" not in supported()
    with pytest.raises(InvalidFile) as e:
        detect("a.xml", b"<r/>")
    assert e.value.code == "format_disabled" and "XML uploads are turned off" in e.value.message
    assert detect("a.json", b"{}").name == "json"  # unlisted formats stay on
    assert unknown_features() == ["jsn"]
    monkeypatch.setattr(s, "enabled_features", {h.name: False for h in enabled_handlers()} | {"xml": False})
    assert enabled_handlers() == () and "every format is turned off" in supported()


def test_config_json_lists_every_format() -> None:
    from backend.core.config import _CONFIG_JSON
    from backend.extraction.registry import HANDLERS

    flags = json.loads(_CONFIG_JSON.read_text())["ENABLED_FEATURES"]
    assert sorted(flags) == sorted(h.name for h in HANDLERS) and all(v is True for v in flags.values())


# --- blocks ----------------------------------------------------------------------------------------------------


def test_catalogue_blocks_tables_and_values(catalogue: Path) -> None:
    r = extract_xml(catalogue, LIMITS)
    meta = r.metadata
    assert meta["root"] == "catalogue" and meta["comments"] == 1 and meta["prose_share"] < 0.5
    assert [(t["path"], t["data_rows"], t["column_count"]) for t in meta["tables"]] == [
        ("/catalogue/contact/hours", 2, 2),
        ("/catalogue/staff/person", 3, 3),
        ("/catalogue/seeds/seed", 48, 6),
    ]
    text = "\n".join(b.content for b in r.blocks)
    assert '/catalogue/shop/@vat_rate: "0.07"' in text and '/catalogue/contact/town: "Brackenmoor"' in text
    assert "Columns: @sku | @organic | name | category | price | stock" in text
    s = catalogue_lines()[1][1]
    assert f"/catalogue/seeds/seed[2]: {s.sku} |  | {s.name} | {s.category} | {s.price} | {s.stock}" in text
    assert "/catalogue/staff/person[1]: Owner | 2016 | Odile Varga" in text
    assert '/catalogue/policy/p: "Unopened packets can be returned within 60 days' in text  # prose: one unit
    assert "germinate & you send a photo" in text
    assert all(len(b.content) <= 1600 for b in r.blocks)
    assert XML.extent(None, meta) == "71 lines"


def test_prose_document_reads_as_lines_not_tables(tmp_path: Path) -> None:
    r = extract_xml(_write(tmp_path, sample_article()), LIMITS)
    assert not r.metadata["tables"] and r.metadata["prose_share"] >= 0.5
    text = r.blocks[0].content
    assert '/article/section[1]/para[1]: "Saving seed lets a garden adapt to its own soil' in text
    assert '/article/section[2]/note/para: "Let the pods dry on the plant before you pick them."' in text


def test_big_children_get_their_own_lines_and_long_texts_continue(tmp_path: Path) -> None:
    nested = "".join(f"<k>{i}</k>" for i in range(40))
    xml = (
        f'<posts><post id="1"><body>hi</body><meta>{nested}</meta></post><post id="2"><body>short</body></post></posts>'
    )
    text = "\n".join(b.content for b in extract_xml(_write(tmp_path, xml), LIMITS).blocks)
    assert "/posts/post[1]: 1 | hi | {40 elements}" in text and '/posts/post[1]/meta/k[40]: "39"' in text
    assert "/posts/post[2]: 2 | short" in text
    long = "word " * 600  # a long text makes the elements document parts, not records
    xml = f'<posts><post id="1"><body>{long}</body></post><post id="2"><body>short</body></post></posts>'
    text = "\n".join(b.content for b in extract_xml(_write(tmp_path, xml), LIMITS).blocks)
    assert '/posts/post[1]/body: "word word' in text and "/posts/post[1]/body (continued): word" in text
    assert '/posts/post[2]/body: "short"' in text


def test_repeated_children_join_in_one_cell_and_leaf_lists_stay_lines(tmp_path: Path) -> None:
    xml = "<r><i n='1'><tag>a</tag><tag>b</tag></i><i n='2'><tag>c</tag></i><w>x</w><w>y</w><e/></r>"
    r = extract_xml(_write(tmp_path, xml), LIMITS)
    text = "\n".join(b.content for b in r.blocks)
    assert "/r/i[1]: 1 | a; b" in text and "/r/i[2]: 2 | c" in text
    assert '/r/w[1]: "x"' in text and '/r/w[2]: "y"' in text  # text-only siblings are not records
    assert "/r/e: (empty)" in text


# --- locations -------------------------------------------------------------------------------------------------


def _quote(block: Any, quote: str) -> dict[str, Any]:
    i = block.content.index(quote)
    return locate("xml", block.content, None, block.format_metadata, i, i + len(quote))


def test_value_quote_maps_to_its_exact_span(catalogue: Path) -> None:
    text = sample_catalogue().decode()
    r = extract_xml(catalogue, LIMITS)
    b = next(b for b in r.blocks if "vat_rate" in b.content)
    loc = _quote(b, '"0.07"')
    (reg,) = loc["regions"]
    assert text[reg["char_start"] : reg["char_end"]] == 'vat_rate="0.07"'
    assert reg["line_start"] == 4 and describe(loc) == "/catalogue/shop/@vat_rate"
    loc = _quote(b, "Brackenmoor")
    assert text[loc["regions"][0]["char_start"] : loc["regions"][0]["char_end"]] == "<town>Brackenmoor</town>"


def test_cell_row_and_header_quotes(catalogue: Path) -> None:
    text = sample_catalogue().decode()
    r = extract_xml(catalogue, LIMITS)
    b = next(b for b in r.blocks if b.section_path == ["/catalogue/seeds/seed"])
    s = catalogue_lines()[1][2]
    loc = _quote(b, s.sku)
    assert describe(loc) == "/catalogue/seeds/seed[3]/@sku"
    assert text[loc["regions"][0]["char_start"] :].startswith(f'sku="{s.sku}"')
    loc = _quote(b, f"/catalogue/seeds/seed[3]: {s.sku} | yes | {s.name} | {s.category} | {s.price} | {s.stock}")
    (reg,) = loc["regions"]
    assert reg["line_start"] == s.line and text[reg["char_start"] : reg["char_end"]].startswith("<seed ")
    loc = _quote(b, "Columns: @sku | @organic")
    assert (
        describe(loc) == "/catalogue/seeds/seed"
        and loc["regions"][0]["line_end"] - loc["regions"][0]["line_start"] > 40
    )
    loc = _quote(b, f"{s.name} | {s.category}")
    assert [r["path"] for r in loc["regions"]] == ["/catalogue/seeds/seed[3]/name", "/catalogue/seeds/seed[3]/category"]


def test_citation_validates_against_the_ir(catalogue: Path) -> None:
    r = extract_xml(catalogue, LIMITS)
    b = next(b for b in r.blocks if "Odile" in b.content)
    ev = {b.block_id: EvidenceBlock(b.block_id, "xml", b.content, None, b.format_metadata, None)}
    v = validate_segment("Odile Varga has owned it since 2016.", [{"block_id": b.block_id, "quote": "Owner | 2016 | Odile Varga"}], ev, 90)  # fmt: skip
    assert v.ok and v.citations[0].location["kind"] == "xml" and v.citations[0].ref == "/catalogue/staff/person[1]"
    bad = validate_segment("Since 2012.", [{"block_id": b.block_id, "quote": "Owner | 2012 | Odile Varga"}], ev, 90)  # fmt: skip
    assert not bad.ok


# --- table queries ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", [c for c in eval_cases() if "gold_plan" in c], ids=lambda c: str(c["id"]))
def test_gold_plans_reproduce_gold_answers(catalogue: Path, case: dict[str, Any]) -> None:
    from eval.runners.run_eval import at_gold, norm

    blocks = run_plan(catalogue, case["gold_plan"], LIMITS)
    assert blocks and all(b.section_path == [COMPUTED_SECTION] for b in blocks)
    text = norm(" ".join(b.content for b in blocks))
    for alts in case["must_contain"]:
        assert any(norm(a) in text for a in alts), (alts, text)
    assert all(at_gold(case, b.source_location.model_dump()) for b in blocks)


def test_query_runs_cite_position_ranges(catalogue: Path) -> None:
    plan = {"queries": [{"table": "/catalogue/seeds/seed", "compute": "sum", "column": "stock"}]}
    (total,) = run_plan(catalogue, plan, LIMITS)
    loc = total.source_location.model_dump()
    assert total.block_id.startswith("xmlq:2:")
    assert loc["regions"][0]["path"] == "/catalogue/seeds/seed[position()>=1 and position()<=48]/stock"
    assert describe(loc) == "/catalogue/seeds/seed[1–48]/stock"
    i = total.content.index("Result:")
    again = locate("xml", total.content, None, total.format_metadata, i, len(total.content))
    assert again["regions"]


def test_unknown_tables_are_dropped_and_planner_sees_groups(catalogue: Path, tmp_path: Path) -> None:
    plan = {
        "queries": [{"table": "/nope", "compute": "count"}, {"table": "/catalogue/staff/person", "compute": "count"}]
    }
    (only,) = run_plan(catalogue, plan, LIMITS)
    assert "Result: 3 rows" in only.content
    meta = extract_xml(catalogue, LIMITS).metadata
    prompt = XML_QUERIES.plan_prompt(meta, "How many herbs?", [])
    assert prompt.index('<table path="/catalogue/seeds/seed"') < prompt.index('<table path="/catalogue/staff/person"')
    assert XML_QUERIES.wanted(meta)
    assert not XML_QUERIES.wanted(extract_xml(_write(tmp_path, sample_article(), "a.xml"), LIMITS).metadata)


def test_prose_share_tells_documents_from_data(tmp_path: Path) -> None:
    assert prose_share(parse(sample_article().decode())) >= 0.5
    assert prose_share(parse(sample_catalogue().decode())) < 0.5
    assert prose_share(parse("<p>short <b>prose</b></p>")) == 0.0  # too little text to judge


def test_extraction_and_queries_run_in_the_sandbox(catalogue: Path, tmp_path: Path) -> None:
    r = run_sandboxed(XML.extract, catalogue, LIMITS, timeout_s=60, mem_mb=1024)
    assert r.metadata["tables"]
    out = run_sandboxed(
        XML_QUERIES.run, catalogue, {"queries": [{"compute": "count"}]}, LIMITS, timeout_s=60, mem_mb=1024
    )
    assert "Result: 2 rows" in out[0].content  # no table named: the first group (opening hours)
    with pytest.raises(InvalidFile) as e:
        run_sandboxed(XML.extract, _write(tmp_path, "<a><b></a>"), LIMITS, timeout_s=60, mem_mb=1024)
    assert e.value.code == "malformed_xml"


def test_size_limit(tmp_path: Path) -> None:
    with pytest.raises(InvalidFile) as e:
        extract_xml(_write(tmp_path, "<a>" + "<b/>" * 100 + "</a>"), ExtractLimits(max_pages=1, max_chars=50))
    assert e.value.code == "too_long"
