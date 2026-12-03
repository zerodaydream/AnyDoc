"""XLSX: package safety, number formats, the formula parser and evaluator, extraction, locations, queries."""

import gzip
import io
import json
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits, ExtractResult, XlsxLocation
from backend.extraction.formats.xlsx.evaluate import MAX_STEPS, Computed, compute_workbook
from backend.extraction.formats.xlsx.formula import Unsupported, parse, shift_formula
from backend.extraction.formats.xlsx.functions import FUNCTIONS
from backend.extraction.formats.xlsx.handler import XlsxHandler
from backend.extraction.formats.xlsx.numfmt import BUILTIN, format_number, serial_to_datetime
from backend.extraction.formats.xlsx.query import XLSX_QUERIES, run_plan
from backend.extraction.formats.xlsx.values import XlError
from backend.extraction.formats.xlsx.workbook import Cell, Sheet, Workbook, read_workbook
from backend.extraction.ooxml import CFB_MAGIC, MAX_PART_BYTES
from backend.extraction.registry import describe, detect, locate
from backend.extraction.sandbox import run_sandboxed
from backend.extraction.tabular.query import COMPUTED_SECTION
from backend.grounding.validator import EvidenceBlock, validate_segment
from backend.tests.xlsxgen import XSheet, build, eval_cases, gold, money, sample_workbook

LIMITS = ExtractLimits(max_pages=500, max_chars=2_000_000)


def _write(tmp_path: Path, data: bytes, name: str = "book.xlsx") -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


@pytest.fixture(scope="module")
def sample(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, ExtractResult]:
    path = _write(tmp_path_factory.mktemp("xlsx"), sample_workbook())
    return path, XlsxHandler().extract(path, LIMITS)


# --- detection and unsafe / malformed files ---------------------------------------------------------------------


def test_detect_by_extension_and_magic() -> None:
    assert detect("Budget.XLSX", b"PK\x03\x04rest").name == "xlsx"
    assert detect("locked.xlsx", CFB_MAGIC + b"\x00" * 8).name == "xlsx"  # extract() explains
    with pytest.raises(InvalidFile) as e:
        detect("sheet.xlsx", b"%PDF-1.7")
    assert e.value.code == "type_mismatch"
    with pytest.raises(InvalidFile) as e:
        detect("old.xls", CFB_MAGIC)
    assert e.value.code == "unsupported_format"


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()


def _replace(data: bytes, part: str, text: str) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for info in src.infolist():
            z.writestr(info.filename, text if info.filename == part else src.read(info.filename))
    return buf.getvalue()


def _tiny(**kw: Any) -> bytes:
    s = XSheet("S")
    s.set("A1", "Name")
    s.set("B1", "Value")
    s.set("A2", "x")
    s.set("B2", 1)
    return build([s], **kw)


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (CFB_MAGIC + b"\x00" * 600, "encrypted"),
        (b"PK\x03\x04 not really a zip", "parse_failed"),
        (_zip({"hello.txt": "hi"}), "type_mismatch"),
        (_tiny(macro=True), "macro_file"),
        (_replace(_tiny(), "xl/worksheets/sheet1.xml", "<worksheet><sheetData><row>"), "parse_failed"),
        (_replace(_tiny(), "xl/worksheets/sheet1.xml", '<!DOCTYPE x [<!ENTITY a "b">]><worksheet/>'), "unsafe_file"),
        (build([XSheet("Empty")]), "no_rows"),
    ],
    ids=["encrypted", "not-zip", "plain-zip", "macro", "broken-xml", "dtd", "empty"],
)
def test_bad_files_fail_with_clear_codes(tmp_path: Path, data: bytes, code: str) -> None:
    with pytest.raises(InvalidFile) as e:
        XlsxHandler().extract(_write(tmp_path, data), LIMITS)
    assert e.value.code == code and e.value.message


def test_decompression_bomb_is_refused_before_reading(tmp_path: Path) -> None:
    bomb = _replace(_tiny(), "xl/sharedStrings.xml", "<sst>" + " " * (MAX_PART_BYTES + 10) + "</sst>")
    with pytest.raises(InvalidFile) as e:
        XlsxHandler().extract(_write(tmp_path, bomb), LIMITS)
    assert e.value.code in ("unsafe_file", "too_large")


def test_too_wide_and_too_long(tmp_path: Path) -> None:
    s = XSheet("Wide")
    s.set("A1", "a")
    s.set("ALM1", "far")  # column 1001
    with pytest.raises(InvalidFile) as e:
        XlsxHandler().extract(_write(tmp_path, build([s])), LIMITS)
    assert e.value.code == "too_wide"
    with pytest.raises(InvalidFile) as e:
        XlsxHandler().extract(_write(tmp_path, _tiny()), ExtractLimits(max_pages=1, max_chars=5))
    assert e.value.code == "too_long"


def test_malformed_files_fail_inside_the_sandbox(tmp_path: Path) -> None:
    with pytest.raises(InvalidFile) as e:
        run_sandboxed(XlsxHandler().extract, _write(tmp_path, b"PK\x03\x04junk"), LIMITS, timeout_s=30, mem_mb=512)
    assert e.value.code == "parse_failed"


# --- number formats ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "code", "text", "exact"),
    [
        (1234.567, "#,##0.00", "1,234.57", 1234.567),
        (0.125, "0%", "13%", 12.5),
        (0.12345, "0.00%", "12.35%", 12.345),
        (-1234.5, BUILTIN[7], "($1,234.50)", -1234.5),
        (0.0, BUILTIN[44], "$-", 0.0),
        (123456789.0, "0.00E+00", "1.23E+08", 123456789.0),
        (1234567.0, '#,##0,"K"', "1,235K", 1234.567),
        (7.0, "00000", "00007", 7.0),
        (0.1 + 0.2, "General", "0.3", 0.1 + 0.2),
        (42.0, '"Total: "General', "Total: 42", 42.0),
        (5.0, "[Red]0.0", "5.0", 5.0),
        (3.5, "[$€-407]#,##0.00", "€3.50", 3.5),
    ],
)
def test_number_formats(value: float, code: str, text: str, exact: float) -> None:
    shown = format_number(value, code)
    assert (shown.text, shown.kind, shown.exact) == (text, "n", exact)


@pytest.mark.parametrize(
    ("value", "code", "text"),
    [
        (45658.0, "d-mmm-yy", "2025-01-01"),
        (45658.5, "m/d/yy h:mm", "2025-01-01 12:00"),
        (0.75, "h:mm:ss AM/PM", "18:00:00"),
        (1.5, "[h]:mm:ss", "36:00:00"),
        (1.0, BUILTIN[14], "1900-01-01"),
    ],
)
def test_dates_are_shown_in_iso_form(value: float, code: str, text: str) -> None:
    assert format_number(value, code) == format_number(value, code)  # deterministic
    shown = format_number(value, code)
    assert (shown.text, shown.kind) == (text, "d")


def test_1904_dates_and_serial_bounds() -> None:
    assert format_number(0.0, "yyyy-mm-dd", date1904=True).text == "1904-01-01"
    assert serial_to_datetime(-1) is None and serial_to_datetime(3e6) is None


# --- formula parser ---------------------------------------------------------------------------------------------


def test_parser_precedence_and_references() -> None:
    assert parse("-2^2") == ("op", "^", ("neg", ("num", 2.0)), ("num", 2.0))  # Excel: 4
    assert parse("1+2*3")[1] == "+"
    assert parse("2^3^2")[2][1] == "^"  # left-associative: 64
    assert parse("'My Sheet'!$A$1:B2") == ("ref", "My Sheet", 1, 0, 2, 1)
    assert parse("Sales!C:C") == ("ref", "Sales", 1, 2, 1_048_576, 2)
    assert parse("_xlfn.IFS(TRUE,1)")[1] == "IFS"
    assert parse("IF(A1,,2)")[2][1] == ("missing",)
    assert parse("LOG10(100)") == ("call", "LOG10", [("num", 100.0)])  # not the cell LOG10


@pytest.mark.parametrize(
    ("formula", "words"),
    [
        ("SUM({1,2})", "array constant"),
        ("Table1[Amount]", "table reference"),
        ("[1]Sheet1!A1", "another workbook"),
        ("SUM(A1:B2 B1:C3)", "union or intersection"),
        ("A1:B2 B1:C3", "union or intersection"),
        ("A1:B2:C3", "reference form"),
        ("SUM(1", "ends too early"),
    ],
)
def test_unsupported_syntax_is_named(formula: str, words: str) -> None:
    with pytest.raises(Unsupported) as e:
        parse(formula)
    assert words in str(e.value)


def test_shared_formula_shifting() -> None:
    assert shift_formula("SUM(A1:$B$5)+C$2+$D3+Sheet2!A1", 2, 1) == "SUM(B3:$B$5)+D$2+$D5+Sheet2!B3"
    assert shift_formula("A1", -1, 0) == "#REF!"
    assert shift_formula('"A1"&A1', 1, 0) == '"A1"&A2'  # text is not a reference


# --- evaluator --------------------------------------------------------------------------------------------------


def F(formula: str, style: int = 0) -> Cell:
    return Cell(None, style, formula, False)


def _eval(cells: dict[str, Any], others: list[Sheet] | None = None, names: dict[str, str] | None = None) -> Any:
    def key(ref: str) -> tuple[int, int]:
        letters = "".join(ch for ch in ref if ch.isalpha())
        col = 0
        for ch in letters:
            col = col * 26 + ord(ch) - 64
        return int(ref[len(letters) :]), col - 1

    parsed = {key(k): v if isinstance(v, Cell) else Cell(v) for k, v in cells.items()}
    book = Workbook([Sheet("S", "visible", parsed), *(others or [])], names or {}, [])
    done = compute_workbook(book)
    return {f"{k}": done[(0, *key(k))] for k, v in cells.items() if isinstance(v, Cell) and not v.cached}


@pytest.mark.parametrize(
    ("formula", "value"),
    [
        ("1+2*3", 7.0),
        ("-2^2", 4.0),
        ("2^3^2", 64.0),
        ("10%*50", 5.0),
        ('"a"&1&TRUE', "a1TRUE"),
        ('"3"+4', 7.0),
        ('"abc"="ABC"', True),
        ('1<"a"', True),
        ("ROUND(2.5,0)", 3.0),
        ("ROUND(-2.5,0)", -3.0),
        ("ROUND(1.005,2)", 1.01),
        ("ROUNDDOWN(-1.9,0)", -1.0),
        ("MOD(-3,2)", 1.0),
        ("INT(-1.5)", -2.0),
        ("1/0", XlError("#DIV/0!")),
        ("SQRT(-1)", XlError("#NUM!")),
        ('IFERROR(1/0,"none")', "none"),
        ('IFNA(NA(),"n/a")', "n/a"),
        ('"x"+1', XlError("#VALUE!")),
        ("DATE(2026,14,1)", 46419.0),  # month overflow rolls into 2027-02-01
        ("YEAR(46419)", 2027.0),
        ("EOMONTH(46054,1)", 46112.0),  # 2026-02-01 -> 2026-03-31
        ("EDATE(46053,1)", 46081.0),  # 2026-01-31 -> 2026-02-28
        ("WEEKDAY(46023)", 5.0),  # 2026-01-01 is a Thursday
        ('TEXT(0.256,"0.0%")', "25.6%"),
        ('SUBSTITUTE("a-b-c","-","+",2)', "a-b+c"),
        ('TRIM("  a   b ")', "a b"),
        ('PROPER("hello wORLD")', "Hello World"),
        ('SEARCH("b*d","abcde")', 2.0),
        ('LEFT("abc",2)&MID("abcdef",3,2)&RIGHT("xyz")', "abcdz"),
        ('CHOOSE(2,"a","b")', "b"),
        ("AND(TRUE,1)", True),
        ("XOR(TRUE,TRUE)", False),
    ],
)
def test_scalar_formulas(formula: str, value: Any) -> None:
    assert _eval({"A1": F(formula)})["A1"] == Computed(value)


def test_ranges_criteria_and_lookups() -> None:
    cells: dict[str, Any] = {
        "A1": "Item", "B1": "Qty", "C1": "Price",
        "A2": "Apple", "B2": 3.0, "C2": 0.5,
        "A3": "Pear", "B3": 2.0, "C3": 1.25,
        "A4": "Plum", "B4": "n/a", "C4": 2.0,
        "D1": F("SUM(B2:B4)"),  # text in a range is skipped
        "D2": F("COUNT(B1:B4)"),
        "D3": F("COUNTA(A:A)"),
        "D4": F('COUNTIF(A2:A4,"p*")'),
        "D5": F('SUMIF(A2:A4,"<>Pear",C2:C4)'),
        "D6": F('AVERAGEIFS(C2:C4,A2:A4,"p*",C2:C4,">1")'),
        "D7": F('VLOOKUP("pear",A2:C4,3,FALSE)'),
        "D8": F("INDEX(A2:C4,MATCH(\"Plum\",A2:A4,0),3)"),
        "D9": F('XLOOKUP("Plum",A2:A4,B2:B4)'),
        "D10": F("SUMPRODUCT(C2:C3,C2:C3)"),
        "D11": F("MATCH(1.3,C2:C4)"),
        "D12": F('VLOOKUP("Kiwi",A2:C4,2,FALSE)'),
        "D13": F("COUNTBLANK(E1:E3)"),
        "D14": F('MAXIFS(C2:C4,A2:A4,"P*")'),
        "D15": F("ROWS(A2:C4)*COLUMNS(A2:C4)"),
    }  # fmt: skip
    got = _eval(cells)
    assert got["D1"].value == 5.0 and got["D2"].value == 2.0 and got["D3"].value == 4.0
    assert got["D4"].value == 2.0 and got["D5"].value == 2.5 and got["D6"].value == pytest.approx(1.625)
    assert got["D7"].value == 1.25 and got["D8"].value == 2.0 and got["D9"].value == "n/a"
    assert got["D10"].value == pytest.approx(1.8125) and got["D11"].value == 2.0
    assert got["D12"].value == XlError("#N/A") and got["D13"].value == 3.0 and got["D14"].value == 2.0
    assert got["D15"].value == 9.0


def test_dependencies_chains_names_and_sheets() -> None:
    data = Sheet("Data", "visible", {(1, 0): Cell(21.0), **{(r, 1): F(f"B{r - 1}+1") for r in range(2, 5001)},
                                     (1, 1): Cell(1.0)})  # fmt: skip
    got = _eval(
        {"A1": F("Data!B5000"), "A2": F("Rate*100"), "A3": F("A1+A2"), "A4": F("'Data'!A1*2")},
        [data],
        {"RATE": "Data!$A$1/100"},
    )
    assert got["A1"].value == 5000.0 and got["A2"].value == 21.0 and got["A3"].value == 5021.0
    assert got["A4"].value == 42.0


def test_what_is_not_computed_says_why() -> None:
    got = _eval(
        {
            "A1": F("TODAY()"),
            "A2": F("A1+1"),
            "A3": F("FOOBAR(1)"),
            "A4": F("A5+1"),
            "A5": F("A4+1"),
            "A6": F("Missing!A1"),
            "A7": F("NoSuchName*2"),
            "A8": F("ROUND()"),
            "A9": F("SUM(1,2)"),
        }
    )
    assert got["A1"] == Computed(None, "it uses TODAY(), whose result changes each time the file is opened")
    assert got["A2"].value is None and "S!A1" in (got["A2"].reason or "")
    assert "FOOBAR() , which" not in (got["A3"].reason or "") and "FOOBAR()" in (got["A3"].reason or "")
    # One cell of the loop is named circular; the other depends on it.
    reasons = {got["A4"].reason, got["A5"].reason}
    assert (
        "it is part of a circular reference" in reasons and "it uses S!A5, which EveryDoc couldn't compute" in reasons
    )
    assert got["A6"].value == XlError("#REF!") and got["A7"].value == XlError("#NAME?")
    assert got["A8"].value is None and "arguments" in (got["A8"].reason or "")
    assert got["A9"].value == 3.0


def test_untaken_if_branch_is_never_evaluated() -> None:
    got = _eval({"A1": F('IF(TRUE,"yes",TODAY())'), "A2": F("IF(1>2,FOOBAR(),2)")})
    assert got["A1"].value == "yes" and got["A2"].value == 2.0


def test_saved_results_are_kept_not_recomputed(tmp_path: Path) -> None:
    s = XSheet("S")
    s.set("A1", 1)
    s.set("A2", 999, formula="A1*2")  # a stale saved result: the file is the source of truth
    book = read_workbook(_write(tmp_path, build([s])))
    assert book.sheets[0].cells[(2, 0)] == Cell(999.0, 0, "A1*2", True)
    assert compute_workbook(book) == {}


def test_step_budget_marks_the_rest_not_computed(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.extraction.formats.xlsx import evaluate

    monkeypatch.setattr(evaluate, "MAX_STEPS", 50)
    got = _eval({f"A{r}": F(f"{r}+1+1+1+1+1") for r in range(1, 40)})
    assert any(c.reason and "more formulas" in c.reason for c in got.values())
    assert MAX_STEPS > 1_000_000


def test_every_function_is_registered_with_an_arity() -> None:
    assert len(FUNCTIONS) >= 90
    assert FUNCTIONS["SUM"].arity == (0, None) and FUNCTIONS["IF"].arity == (1, 3)
    assert FUNCTIONS["VLOOKUP"].arity == (3, 4) and FUNCTIONS["ROW"].arity == (0, 1)


# --- workbook reading -------------------------------------------------------------------------------------------


def test_workbook_structure(sample: tuple[Path, ExtractResult]) -> None:
    book = read_workbook(sample[0])
    sales, summary, notes = book.sheets
    assert [s.name for s in book.sheets] == ["Sales", "Summary", "Notes"]
    assert notes.state == "hidden" and 9 - 1 in sales.hidden_cols and 20 in sales.hidden_rows
    assert sales.merged == [(1, 0, 1, 8)] and sales.widths[3] == 18
    assert sales.cells[(4, 6)].formula == "E4*F4" and sales.cells[(30, 6)].formula == "E30*F30"  # shared, shifted
    assert sales.cells[(30, 6)].cached and not summary.cells[(4, 1)].cached
    assert book.names == {"TARGET": "Notes!$B$2"}


def test_inline_strings_booleans_errors_and_sheet_scoped_names(tmp_path: Path) -> None:
    sheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1">'
        '<c r="A1" t="inlineStr"><is><r><t>Hel</t></r><r><t>lo</t></r></is></c><c r="B1" t="b"><v>1</v></c>'
        '<c r="C1" t="e"><v>#N/A</v></c><c r="D1" t="d"><v>2026-03-01T00:00:00</v></c><c><v>5</v></c>'
        "</row></sheetData></worksheet>"
    )
    data = _replace(_tiny(), "xl/worksheets/sheet1.xml", sheet)
    data = _replace(
        data,
        "xl/workbook.xml",
        zipfile.ZipFile(io.BytesIO(data))
        .read("xl/workbook.xml")
        .decode()
        .replace(
            "</sheets>",
            '</sheets><definedNames><definedName name="Rate" localSheetId="0">0.2</definedName>'
            '<definedName name="_xlnm.Print_Area">S!$A$1</definedName></definedNames>',
        ),
    )
    book = read_workbook(_write(tmp_path, data))
    cells = book.sheets[0].cells
    assert cells[(1, 0)].value == "Hello" and cells[(1, 1)].value is True
    assert cells[(1, 2)].value == XlError("#N/A") and cells[(1, 3)].value == "2026-03-01T00:00:00"
    assert cells[(1, 4)].value == 5.0  # no r attribute: the next column
    assert book.names == {"S!RATE": "0.2"}


# --- extraction -------------------------------------------------------------------------------------------------


def test_blocks_name_their_sheet_and_mark_formulas(sample: tuple[Path, ExtractResult]) -> None:
    _, result = sample
    meta = result.metadata
    assert meta["sheet_count"] == 3 and meta["computed_count"] == 18 and meta["uncomputed_count"] == 1
    assert [(s["name"], s["header_row"], s["data_rows"]) for s in meta["sheets"]] == [
        ("Sales", 3, 60), ("Summary", 3, 9), ("Notes", 1, 3)
    ]  # fmt: skip
    assert XlsxHandler().extent(None, meta) == "3 sheets, 72 rows"
    sales = [b for b in result.blocks if b.section_path == ["Sheet Sales"]]
    first = sales[0].content.split("\n")
    assert first == ["Row 1: Fernleaf Garden Supply - 2026 Sales"]  # the title line, not a header
    body = sales[1].content
    assert body.startswith("Columns: Invoice | Date | Region | Product | Units | Unit Price | Revenue | Discount | "
                           "Unit Cost (hidden column)")  # fmt: skip
    assert "Formula in G4: =E4*F4\n" in body and "Row 20 (hidden row): " in "".join(b.content for b in sales)
    summary = "\n".join(b.content for b in result.blocks if b.section_path == ["Sheet Summary"])
    g = gold()
    assert f"Row 6: East | ${money(g['revenue']['East'])} | {g['units']['East']} | {g['share']['East']}%" in summary
    assert "=SUM(B4:B7) (no saved result; computed by EveryDoc)" in summary
    assert "=TODAY() (no saved result; EveryDoc couldn't compute it: it uses TODAY()" in summary
    assert "Row 13: Top invoice product | " + g["top"].product in summary
    assert any(b.section_path == ["Sheet Notes (hidden sheet)"] for b in result.blocks)


def test_renditions_carry_what_the_viewer_needs(sample: tuple[Path, ExtractResult]) -> None:
    r = sample[1].renditions
    assert set(r) == {"workbook.json", "sheet-0.json", "sheet-1.json", "sheet-2.json"}
    index = json.loads(gzip.decompress(r["workbook.json"]))
    assert [s["name"] for s in index["sheets"]] == ["Sales", "Summary", "Notes"]
    s1 = json.loads(gzip.decompress(r["sheet-1.json"]))
    assert s1["header_row"] == 3 and s1["merged"] == [[1, 0, 1, 3]]
    row6 = next(c for c in s1["cells"] if c[0] == 6)
    assert row6[1][0] == "East" and row6[2] == "snnn"
    assert s1["formulas"]["6:1"].startswith("=SUMIF(") and "6:1" in s1["computed"]
    assert "TODAY()" in s1["uncomputed"]["12:1"]
    s0 = json.loads(gzip.decompress(r["sheet-0.json"]))
    assert s0["hidden_cols"] == [8] and s0["hidden_rows"] == [20]


def test_exact_numbers_behind_rounded_display(tmp_path: Path) -> None:
    s = XSheet("S")
    s.set("A1", "Item")
    s.set("B1", "Amount")
    for r, v in [(2, 1234.56), (3, 10.4), (4, 0.25)]:
        s.set(f"A{r}", f"i{r}")
        s.set(f"B{r}", v, 5)  # "#,##0": shows 1,235 / 10 / 0
    path = _write(tmp_path, build([s]))
    result = XlsxHandler().extract(path, LIMITS)
    assert "Row 2: i2 | 1,235" in result.blocks[0].content
    blocks = run_plan(path, {"queries": [{"sheet": "S", "compute": "sum", "column": "Amount"}]}, LIMITS)
    assert 'Result: sum of "Amount" = 1245' in blocks[0].content  # 1245.21, shown with the column's 0 decimals


# --- locations and labels ---------------------------------------------------------------------------------------


def test_quote_maps_to_exact_cells_and_labels(sample: tuple[Path, ExtractResult]) -> None:
    _, result = sample
    block = next(b for b in result.blocks if b.section_path == ["Sheet Summary"] and "Row 6: East" in b.content)
    ev = EvidenceBlock(block.block_id, "xlsx", block.content, None, block.format_metadata, None)
    g = gold()
    quote = f"East | ${money(g['revenue']['East'])}"
    v = validate_segment(f"East earned ${money(g['revenue']['East'])}.", [{"block_id": block.block_id, "quote": quote}],
                         {block.block_id: ev}, 0.9)  # fmt: skip
    assert v.ok, v.reason
    location = v.citations[0].location
    assert location["kind"] == "xlsx"
    loc = XlsxLocation.model_validate(location)
    assert loc.sheet == 1 and loc.sheet_name == "Summary"
    assert [(r.row_start, r.col_start, r.col_end) for r in loc.regions] == [(6, 0, 1)]
    assert describe(location) == "Summary!A6:B6"
    start = block.content.index("=SUMIF(Sales!$C$4:$C$63,A6")
    formula_loc = locate("xlsx", block.content, None, block.format_metadata, start, start + 10)
    assert formula_loc["regions"] == [{"row_start": 6, "row_end": 6, "col_start": 1, "col_end": 1}]
    assert describe({**formula_loc, "sheet_name": "Q3 2026"}) == "'Q3 2026'!B6"


# --- table queries ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", [c for c in eval_cases() if c["answerable"]], ids=lambda c: c["id"])
def test_eval_gold_plans_give_gold_answers(sample: tuple[Path, ExtractResult], case: dict[str, Any]) -> None:
    blocks = run_plan(sample[0], case["gold_plan"], LIMITS)
    text = " ".join(b.content for b in blocks).replace(",", "").casefold()
    assert blocks and all(b.section_path == [COMPUTED_SECTION] for b in blocks)
    for alts in case["must_contain"]:
        assert any(a.replace(",", "").casefold() in text for a in alts), (case["id"], alts, text[:400])


def test_unknown_sheet_or_column_is_dropped_not_guessed(sample: tuple[Path, ExtractResult]) -> None:
    plan = {
        "queries": [
            {"sheet": "Nope", "compute": "count"},
            {"sheet": "Sales", "compute": "sum", "column": "Profit"},
            {"sheet": "sales", "compute": "count"},  # sheet names match case-insensitively
        ]
    }
    blocks = run_plan(sample[0], plan, LIMITS)
    assert len(blocks) == 1 and blocks[0].format_metadata["sheet_name"] == "Sales"
    assert blocks[0].block_id.startswith("xlsxq:0:") and "Result: 60 rows" in blocks[0].content


def test_computed_sum_uses_unsaved_formula_results(sample: tuple[Path, ExtractResult]) -> None:
    blocks = run_plan(
        sample[0],
        {"queries": [{"sheet": "Summary", "compute": "sum", "column": "Revenue",
                      "where": [{"column": "Region", "op": "one_of", "values": ["North", "South", "East", "West"]}]}]},
        LIMITS,
    )  # fmt: skip
    total = gold()["total"]
    assert f"= {total.quantize(Decimal('0.01'))}" in blocks[0].content


def test_plan_prompt_lists_sheets(sample: tuple[Path, ExtractResult]) -> None:
    prompt = XLSX_QUERIES.plan_prompt(sample[1].metadata, "total revenue?", [])
    assert '<table sheet="Sales" data_rows="60"' in prompt
    assert '<table sheet="Notes" state="hidden"' in prompt
    assert "every query names" in XLSX_QUERIES.plan_system.casefold() or "names its" in XLSX_QUERIES.plan_system
    assert '<column name="Revenue" type="number"' in prompt
