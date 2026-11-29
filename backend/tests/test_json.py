"""JSON / JSON Lines: parsing with exact spans, detection, blocks, locations, table queries, malformed files."""

import json
from pathlib import Path
from typing import Any

import pytest

from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits
from backend.extraction.formats.json.extractor import extract_json
from backend.extraction.formats.json.handler import JSON, JSONL
from backend.extraction.formats.json.parse import MAX_DEPTH, parse, step
from backend.extraction.formats.json.query import JSON_QUERIES, JSONL_QUERIES, run_plan
from backend.extraction.registry import describe, detect, locate
from backend.extraction.sandbox import run_sandboxed
from backend.extraction.tabular.query import COMPUTED_SECTION
from backend.grounding.validator import EvidenceBlock, validate_segment
from backend.tests.jsongen import EDGE_FILES, eval_cases, parity_expectations, products, sample_store, store_lines

LIMITS = ExtractLimits(max_pages=500, max_chars=2_000_000)
ROOT = Path(__file__).resolve().parents[2]


def _write(tmp_path: Path, data: bytes | str, name: str = "t.json") -> Path:
    p = tmp_path / name
    p.write_bytes(data.encode() if isinstance(data, str) else data)
    return p


@pytest.fixture
def store(tmp_path: Path) -> Path:
    return _write(tmp_path, sample_store(), "store.json")


# --- parsing ---------------------------------------------------------------------------------------------------


def test_spans_paths_and_values() -> None:
    text = '{"a": [1, {"b": "x\\u00e9"}, true], "c d": null, "e": -2.5e3}'
    doc = parse(text)
    got = {doc.path(i): (n.kind, text[n.start : n.end], n.value) for i, n in enumerate(doc.nodes)}
    assert got["$.a[1].b"] == ("string", '"x\\u00e9"', "xé")
    assert got["$['c d']"] == ("null", "null", "null")
    assert got["$.e"] == ("number", "-2.5e3", "-2.5e3")
    assert got["$.a"][1] == '[1, {"b": "x\\u00e9"}, true]'
    assert doc.syntax == "json" and doc.max_depth == 3


def test_path_steps_escape_like_rfc9535() -> None:
    assert step("name") == ".name" and step("_x1") == "._x1"
    assert step("two words") == "['two words']" and step("") == "['']"
    assert step("it's") == "['it\\'s']" and step("a\\b") == "['a\\\\b']" and step("\n") == "['\\u000a']"


def test_comments_and_trailing_commas_make_jsonc() -> None:
    doc = parse(EDGE_FILES["comments.json"].decode())
    assert doc.syntax == "jsonc" and doc.comments == 2 and doc.trailing_commas == 3
    assert [doc.path(i) for i in range(len(doc.nodes))] == ["$", "$.a", "$.b", "$.b[0]", "$.b[1]", "$.c", "$.c.d"]


def test_duplicate_keys_are_kept() -> None:
    doc = parse(EDGE_FILES["duplicates.json"].decode())
    assert doc.duplicate_keys == 1
    assert [doc.nodes[i].value for i in doc.nodes[0].children[:2]] == ["1", "2"]


def test_json_lines_records() -> None:
    doc = parse(EDGE_FILES["records.jsonl"].decode(), lines_mode=True)
    root = doc.nodes[0]
    assert doc.syntax == "jsonl" and len(root.children) == 4
    assert [doc.path(i) for i in root.children] == ["$[0]", "$[1]", "$[2]", "$[3]"]
    assert doc.span(root.children[1])[2] == 3  # line 3: the blank line keeps numbering


@pytest.mark.parametrize(
    ("text", "lines", "message"),
    [
        ('{"a": 1,, "b": 2}', False, "expected a quoted member name"),
        ("[1 2]", False, "expected ',' or ']'"),
        ('{"a": 01}', False, "expected a value"),
        ("NaN", False, "expected a value"),
        ("[Infinity]", False, "expected a value"),
        ("{'a': 1}", False, "expected a quoted member name"),
        ("{a: 1}", False, "expected a quoted member name"),
        ('["never closed]', False, "unterminated string"),
        ('{"a": [1, 2}', False, "expected ',' or ']'"),
        ('{"a": 1', False, "the file ends before '}'"),
        ("/* open", False, "comment is never closed"),
        ('{"a": 1}\n{"b": 2}', False, "name it .jsonl"),
        ('{"a":\n 1}\n', True, "exactly one complete JSON value"),
        ('{"a": 1} x\n', True, "exactly one complete JSON value"),
        ("[1, 2,]\n", True, "a comma before ']'"),
        ('// no comments here\n{"a": 1}\n', True, "expected a value"),
        ('{"tab": "a\tb"}', False, "invalid control character"),
    ],
)
def test_malformed_json_names_line_and_column(text: str, lines: bool, message: str) -> None:
    with pytest.raises(InvalidFile) as e:
        parse(text, lines_mode=lines)
    assert e.value.code == "malformed_json" and message in e.value.message and "line " in e.value.message


def test_error_position_is_the_problem() -> None:
    with pytest.raises(InvalidFile) as e:
        parse('{\n  "a": 1,\n  "b": tru\n}')
    assert "(line 3, column 8)" in e.value.message


def test_empty_deep_and_huge() -> None:
    for text, lines in (("   \n", False), ("\n\n", True)):
        with pytest.raises(InvalidFile) as e:
            parse(text, lines_mode=lines)
        assert e.value.code == "empty"
    with pytest.raises(InvalidFile) as e:
        parse("[" * (MAX_DEPTH + 1) + "]" * (MAX_DEPTH + 1))
    assert e.value.code == "too_deep"
    assert parse("[" * MAX_DEPTH + "]" * MAX_DEPTH).max_depth == MAX_DEPTH


def test_parity_fixtures_are_current() -> None:
    fixtures = ROOT / "frontend/web/src/viewers/json/fixtures"
    assert json.loads((fixtures / "expected.json").read_text()) == json.loads(json.dumps(parity_expectations()))
    for name, data in {**EDGE_FILES, "store.json": sample_store()}.items():
        assert (fixtures / name).read_bytes() == data, f"{name}: run `uv run python -m backend.tests.jsongen`"


# --- detection -------------------------------------------------------------------------------------------------


def test_detection() -> None:
    assert detect("a.json", b'{"a": 1}') is JSON
    assert detect("a.jsonc", b"// settings\n{}") is JSON
    assert detect("a.json", b"\xef\xbb\xbf  [1]") is JSON
    assert detect("a.jsonl", b'{"a": 1}\n') is JSONL and detect("a.ndjson", b"[1]\n") is JSONL
    for name, head in (("a.json", b"\x89PNG\r\n\x1a\n\x00\x00"), ("a.json", b"<html></html>"), ("a.jsonl", b"// x")):
        with pytest.raises(InvalidFile) as e:
            detect(name, head)
        assert e.value.code == "type_mismatch"


# --- blocks ----------------------------------------------------------------------------------------------------


def test_store_blocks_tables_and_values(store: Path) -> None:
    r = extract_json(store, LIMITS, lines_mode=False)
    meta = r.metadata
    assert meta["syntax"] == "jsonc" and meta["comments"] == 1 and meta["root"] == "object"
    assert [(t["path"], t["data_rows"], t["column_count"]) for t in meta["tables"]] == [
        ("$.staff", 5, 3),
        ("$.products", 60, 6),
    ]
    text = "\n".join(b.content for b in r.blocks)
    assert '$.store.opening_hours.saturday: "10:00-16:00"' in text
    assert "$.store.opening_hours.sunday: null" in text
    assert "$.settings.tax_rate: 0.19" in text
    assert "Columns: name | role | since" in text
    assert "$.staff[0]: Mira Okafor | Manager | 2019" in text
    p = products()[4]
    assert f'$.products[4]: {p.sku} | {p.name} | {p.category} | {float(p.price)} | {p.stock} | ["sale"]' in text
    q = products()[5]
    assert f"$.products[5]: {q.sku} | {q.name} | {q.category} | {float(q.price)} | {q.stock} | \n" in text  # no tags
    tables = [b for b in r.blocks if b.format_metadata["layout"] == "table"]
    assert {b.section_path[0] for b in tables} == {"$.staff", "$.products"}
    assert all(len(b.content) <= 1600 for b in r.blocks)
    assert JSON.extent(None, meta) == "83 lines"


def test_long_strings_continue_and_big_members_get_their_own_lines(tmp_path: Path) -> None:
    long = "word " * 600
    records = [{"id": 1, "body": long, "meta": {"k": list(range(80))}}, {"id": 2, "body": "short"}]
    r = extract_json(_write(tmp_path, json.dumps({"posts": records})), LIMITS, lines_mode=False)
    text = "\n".join(b.content for b in r.blocks)
    assert "$.posts[0]: 1 | word word" in text and "{1 keys}" in text  # the cell is cut, the summary is ours
    assert '$.posts[0].body: "word word' in text and "$.posts[0].body (continued): word" in text
    assert "$.posts[0].meta.k[79]: 79" in text
    assert "$.posts[1]: 2 | short" in text


def test_json_lines_blocks_and_extent(tmp_path: Path) -> None:
    lines = "".join(json.dumps({"id": i, "level": "warn" if i % 3 else "error", "ms": i * 10}) + "\n" for i in range(9))
    r = extract_json(_write(tmp_path, lines, "log.jsonl"), LIMITS, lines_mode=True)
    assert r.metadata["records"] == 9 and r.metadata["tables"][0]["path"] == "$"
    assert "$[3]: 3 | error | 30" in r.blocks[0].content
    assert JSONL.extent(None, r.metadata) == "9 records"
    mixed = extract_json(_write(tmp_path, EDGE_FILES["records.jsonl"], "m.jsonl"), LIMITS, lines_mode=True)
    assert not mixed.metadata["tables"] and '$[3]: "text"' in mixed.blocks[0].content


def test_scalar_and_empty_containers(tmp_path: Path) -> None:
    r = extract_json(_write(tmp_path, EDGE_FILES["scalar.json"]), LIMITS, lines_mode=False)
    assert r.blocks[0].content == "$: -12.5e3" and r.metadata["root"] == "number"
    r = extract_json(_write(tmp_path, EDGE_FILES["nested.json"]), LIMITS, lines_mode=False)
    assert r.blocks[0].content.splitlines()[:3] == ["$.a.b.c[0]: []", "$.a.b.c[1]: {}", "$.a.b.c[2][0]: 1"]
    assert "$['two words']: true" in r.blocks[0].content and "$['']: null" in r.blocks[0].content


# --- locations -------------------------------------------------------------------------------------------------


def _quote(block: Any, quote: str) -> dict[str, Any]:
    i = block.content.index(quote)
    return locate("json", block.content, None, block.format_metadata, i, i + len(quote))


def test_value_quote_maps_to_its_exact_span(store: Path) -> None:
    text = sample_store().decode()
    r = extract_json(store, LIMITS, lines_mode=False)
    b = next(b for b in r.blocks if "saturday" in b.content)
    loc = _quote(b, '"10:00-16:00"')
    (reg,) = loc["regions"]
    assert text[reg["char_start"] : reg["char_end"]] == '"10:00-16:00"'
    assert reg["line_start"] == reg["line_end"] == 8 and describe(loc) == "$.store.opening_hours.saturday"
    loc = _quote(b, "$.settings.tax_rate")  # the path text maps to its value too
    assert text[loc["regions"][0]["char_start"] : loc["regions"][0]["char_end"]] == "0.19"


def test_cell_row_and_header_quotes(store: Path) -> None:
    text = sample_store().decode()
    r = extract_json(store, LIMITS, lines_mode=False)
    b = next(b for b in r.blocks if b.section_path == ["$.products"])
    p = store_lines()[1][2]
    loc = _quote(b, p.sku)
    assert describe(loc) == "$.products[2].sku" and text[loc["regions"][0]["char_start"] :].startswith(f'"{p.sku}"')
    whole = f"$.products[2]: {p.sku} | {p.name} | {p.category} | {float(p.price)} | {p.stock}"
    loc = _quote(b, whole)
    (reg,) = loc["regions"]
    assert describe(loc) == "$.products[2]" and text[reg["char_start"]] == "{" and text[reg["char_end"] - 1] == "}"
    assert reg["line_start"] == p.line
    loc = _quote(b, "Columns: sku | name")
    assert describe(loc) == "$.products" and loc["regions"][0]["line_end"] - loc["regions"][0]["line_start"] > 50
    loc = _quote(b, f"{p.name} | {p.category}")
    assert [r["path"] for r in loc["regions"]] == ["$.products[2].name", "$.products[2].category"]
    assert describe(loc) == "$.products[2].name and 1 more"


def test_citation_validates_against_the_ir(store: Path) -> None:
    r = extract_json(store, LIMITS, lines_mode=False)
    b = next(b for b in r.blocks if "Mira" in b.content)
    ev = {b.block_id: EvidenceBlock(b.block_id, "json", b.content, None, b.format_metadata, None)}
    v = validate_segment("Mira Okafor manages the store since 2019.", [{"block_id": b.block_id, "quote": "Mira Okafor | Manager | 2019"}], ev, 90)  # fmt: skip
    assert v.ok and v.citations[0].location["kind"] == "json" and v.citations[0].ref == "$.staff[0]"
    bad = validate_segment("Okafor since 2017.", [{"block_id": b.block_id, "quote": "Mira Okafor | Manager | 2019"}], ev, 90)  # fmt: skip
    assert not bad.ok


# --- table queries ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", [c for c in eval_cases() if "gold_plan" in c], ids=lambda c: str(c["id"]))
def test_gold_plans_reproduce_gold_answers(store: Path, case: dict[str, Any]) -> None:
    from eval.runners.run_eval import at_gold, norm

    blocks = run_plan(store, case["gold_plan"], LIMITS, lines_mode=False)
    assert blocks and all(b.section_path == [COMPUTED_SECTION] for b in blocks)
    text = norm(" ".join(b.content for b in blocks))
    for alts in case["must_contain"]:
        assert any(norm(a) in text for a in alts), (alts, text)
    assert all(at_gold(case, b.source_location.model_dump()) for b in blocks)


def test_query_rows_name_elements_and_cite_runs(store: Path) -> None:
    plan = {"queries": [{"table": "$.products", "compute": "rows", "column": "price", "order": "descending", "limit": 2},
                        {"table": "$.products", "compute": "sum", "column": "stock",
                         "where": [{"column": "category", "op": "equals", "value": "Tents"}]}]}  # fmt: skip
    rows, total = run_plan(store, plan, LIMITS, lines_mode=False)
    assert rows.block_id.startswith("jsonq:1:") and "\n$.products[" in rows.content
    loc = total.source_location.model_dump()
    assert all(r["keys"] == ["category", "stock"] for r in loc["regions"])
    assert loc["regions"][0]["path"].endswith("['category','stock']")
    # Validator re-locates from the block's own metadata: same answer as at creation.
    i = total.content.index("Result:")
    again = locate("json", total.content, None, total.format_metadata, i, len(total.content))
    assert again["regions"] and again["regions"][0]["char_start"] >= loc["regions"][0]["char_start"]


def test_unknown_tables_and_columns_are_dropped(store: Path) -> None:
    plan = {"queries": [{"table": "$.nope", "compute": "count"}, {"table": "$.staff", "compute": "sum", "column": "x"},
                        {"table": "$.staff", "compute": "count"}]}  # fmt: skip
    (only,) = run_plan(store, plan, LIMITS, lines_mode=False)
    assert "Rows matched: 5 of 5" in only.content and "Result: 5 rows" in only.content


def test_planner_sees_arrays_and_is_skipped_without_them(store: Path, tmp_path: Path) -> None:
    meta = extract_json(store, LIMITS, lines_mode=False).metadata
    prompt = JSON_QUERIES.plan_prompt(meta, "How many tents?", [])
    assert prompt.index('<table path="$.products"') < prompt.index('<table path="$.staff"')  # largest first
    assert JSON_QUERIES.wanted(meta)
    cfg = extract_json(_write(tmp_path, '{"a": {"b": 1}}'), LIMITS, lines_mode=False).metadata
    assert not JSON_QUERIES.wanted(cfg)


def test_json_lines_queries(tmp_path: Path) -> None:
    lines = "".join(json.dumps({"id": i, "ms": i * 10}) + "\n" for i in range(10))
    path = _write(tmp_path, lines, "log.jsonl")
    (b,) = JSONL_QUERIES.run(path, {"queries": [{"table": "$", "compute": "sum", "column": "ms"}]}, LIMITS)
    (reg,) = b.source_location.model_dump()["regions"]
    assert "= 450" in b.content and reg["path"] == "$[0:10].ms" and (reg["line_start"], reg["line_end"]) == (1, 10)


def test_extraction_and_queries_run_in_the_sandbox(store: Path, tmp_path: Path) -> None:
    r = run_sandboxed(JSON.extract, store, LIMITS, timeout_s=60, mem_mb=1024)
    assert r.metadata["tables"]
    out = run_sandboxed(JSON_QUERIES.run, store, {"queries": [{"compute": "count"}]}, LIMITS, timeout_s=60, mem_mb=1024)
    assert "Result: 5 rows" in out[0].content  # no table named: the first array
    with pytest.raises(InvalidFile) as e:
        run_sandboxed(JSON.extract, _write(tmp_path, '{"a": [1,'), LIMITS, timeout_s=60, mem_mb=1024)
    assert e.value.code == "malformed_json"


def test_size_limit(tmp_path: Path) -> None:
    with pytest.raises(InvalidFile) as e:
        extract_json(_write(tmp_path, "[" + "1," * 100 + "1]"), ExtractLimits(max_pages=1, max_chars=50), False)
    assert e.value.code == "too_long"
