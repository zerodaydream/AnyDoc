"""PPTX: deck reading, detection and refusals, render alignment, locations, citations, table queries, renderer."""

import gzip
import io
import json
import os
import stat
import zipfile
from pathlib import Path
from typing import Any

import pytest

from backend.core.config import get_settings
from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits
from backend.extraction.formats.pptx import extractor as pptx_extractor
from backend.extraction.formats.pptx.deck import read_deck
from backend.extraction.formats.pptx.extractor import DECK_RENDITION, PDF_RENDITION, extract_pptx
from backend.extraction.formats.pptx.handler import PptxHandler
from backend.extraction.formats.pptx.query import PPTX_QUERIES, run_plan
from backend.extraction.formats.pptx.render import Rendered, render_pdf, soffice_path
from backend.extraction.registry import describe, detect, locate
from backend.extraction.sandbox import run_sandboxed
from backend.grounding.validator import EvidenceBlock, validate_segment
from backend.tests.pdfgen import Page, Text, make_pdf
from backend.tests.pptxgen import Box, SlideSpec, make_pptx, sample_deck

LIMITS = ExtractLimits(max_pages=500, max_chars=2_000_000)
PPTX = PptxHandler()
H = 540.0


@pytest.fixture(autouse=True)
def no_renderer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests don't run LibreOffice unless they ask for it (test_real_render)."""
    monkeypatch.setattr(get_settings(), "soffice_path", "/nonexistent/soffice")


@pytest.fixture
def deck(tmp_path: Path) -> Path:
    p = tmp_path / "deck.pptx"
    p.write_bytes(sample_deck())
    return p


def _r(location: dict[str, Any]) -> dict[str, Any]:
    """The single region of a PPTX location."""
    assert location["kind"] == "pptx" and len(location["regions"]) == 1
    return dict(location["regions"][0])


def _write(tmp_path: Path, data: bytes, name: str = "t.pptx") -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


def _fake_render(monkeypatch: pytest.MonkeyPatch, pages: list[Page]) -> None:
    pdf = make_pdf(pages)
    monkeypatch.setattr(pptx_extractor, "render_pdf", lambda path: Rendered(pdf, "", "fake"))


def _t(x: float, top: float, s: str, size: float = 18) -> Text:
    """Text whose baseline sits `size` below `top` (slide coordinates, top-left origin)."""
    return Text(x, H - top - size, size, s)


def _page(*texts: Text) -> Page:
    return Page(list(texts), media=(0, 0, 960, H))


# --- reading ---------------------------------------------------------------------------------------------------


def test_deck_structure(deck: Path) -> None:
    d = read_deck(deck, 500)
    assert (d.width, d.height, d.title) == (960.0, 540.0, "Harbor Lights Annual Review")
    assert [s.hidden for s in d.slides] == [False] * 5 + [True]
    assert [s.section for s in d.slides] == ["Opening", "Opening", "Results", "Results", "Results", "Appendix"]
    assert d.slides[1].title == "Volunteer program"
    s1 = d.slides[0]
    assert s1.shapes[0].kind == "title" and s1.shapes[0].box == (48.0, 21.6, 912.0, 108.0)  # layout frame
    assert s1.notes == "Welcome everyone and thank the volunteers."  # slide number placeholder left out


def test_groups_rotation_links_footers(deck: Path) -> None:
    s2 = read_deck(deck, 500).slides[1]
    text = {sh.paras[0]: sh for sh in s2.shapes}
    assert text["Coastal cleanups: 41"].box == (520.0, 140.0, 700.0, 200.0)  # group offset applied
    assert text["Schools visited: 17"].box == (720.0, 140.0, 900.0, 200.0)
    assert text["Volunteers logged 12,480 hours"].links == ["https://example.org/volunteers"]
    assert text["Harbor Lights — internal"].placeholder == "ftr"
    rot = next(sh for sh in read_deck(deck, 500).slides[4].shapes if sh.paras == ["Rotated stamp"])
    assert rot.rot == 20


def test_tables_charts_smartart_pictures_comments(deck: Path) -> None:
    d = read_deck(deck, 500)
    table = next(sh for sh in d.slides[2].shapes if sh.kind == "table")
    assert table.rows[0] == ["Region", "Donors", "Amount"] and table.rows[3] == ["Bay", "410", "$52,300"]
    chart = next(sh for sh in d.slides[3].shapes if sh.kind == "chart")
    assert chart.title == "Meals served per quarter"
    assert chart.rows[0] == ["Category", "2025", "2026"] and chart.rows[4] == ["Q4", "2400", "2950"]
    smart = next(sh for sh in d.slides[4].shapes if sh.kind == "smartart")
    assert smart.paras == ["Intake call", "Needs review", "Volunteer match"]  # connector text left out
    pic = next(sh for sh in d.slides[4].shapes if sh.kind == "picture")
    assert pic.alt == "Photo of the new harbor food pantry"
    assert [(c.author, c.text) for c in d.slides[1].comments] == [
        ("Mara Quint", "Check the hours figure against the volunteer log.")
    ]
    assert [(c.author, c.text) for c in d.slides[2].comments] == [("Ilse Varga", "Bay region includes the gala.")]


# --- detection and refusals ------------------------------------------------------------------------------------


def test_detection(deck: Path) -> None:
    assert detect("Q3.PPTX", deck.read_bytes()[:16]).name == "pptx"
    with pytest.raises(InvalidFile) as e:
        detect("deck.pptx", b"%PDF-1.7\n")
    assert e.value.code == "type_mismatch"
    with pytest.raises(InvalidFile) as e:
        detect("old.ppt", b"\xd0\xcf\x11\xe0")
    assert e.value.code == "unsupported_format"


def test_refusals(tmp_path: Path) -> None:
    from backend.tests.docxgen import make_docx, p

    cases = [
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 504, "encrypted"),
        (b"PK\x03\x04 not really a zip", "parse_failed"),
        (make_docx(p("hello")), "type_mismatch"),
    ]
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(sample_deck())) as src, zipfile.ZipFile(buf, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "ppt/slides/slide1.xml":
                data = data.replace(b"?>", b'?><!DOCTYPE x [<!ENTITY a "b">]>', 1)
            dst.writestr(name, data)
    cases.append((buf.getvalue(), "unsafe_file"))
    for data, code in cases:
        with pytest.raises(InvalidFile) as e:
            extract_pptx(_write(tmp_path, data), LIMITS)
        assert e.value.code == code, (code, e.value.message)


def test_limits(tmp_path: Path) -> None:
    many = make_pptx([SlideSpec([Box("title", paras=[f"S{i}"])]) for i in range(4)])
    with pytest.raises(InvalidFile) as e:
        extract_pptx(_write(tmp_path, many), ExtractLimits(max_pages=3, max_chars=1000))
    assert e.value.code == "too_many_pages" and "4 slides" in e.value.message
    with pytest.raises(InvalidFile) as e:
        extract_pptx(_write(tmp_path, make_pptx([])), LIMITS)
    assert e.value.code == "no_slides"
    with pytest.raises(InvalidFile) as e:
        extract_pptx(_write(tmp_path, many), ExtractLimits(max_pages=500, max_chars=3))
    assert e.value.code == "too_long"


# --- blocks without a render -----------------------------------------------------------------------------------


def test_blocks_without_renderer(deck: Path) -> None:
    r = extract_pptx(deck, LIMITS)
    m = r.metadata
    assert (m["rendered"], m["render_reason"], m["slides"], m["hidden_slides"]) == (False, "renderer_missing", 6, [6])
    assert set(r.renditions) == {DECK_RENDITION} and r.page_count == 6
    contents = [b.content for b in r.blocks]
    assert contents.count("Harbor Lights — internal") == 1  # the repeated footer is indexed once
    assert "Picture: Photo of the new harbor food pantry" in contents
    assert "Chart: Meals served per quarter" in contents
    assert "Comment by Ilse Varga: Bay region includes the gala." in contents
    assert "Intake call\nNeeds review\nVolunteer match" in contents
    title = r.blocks[0]
    assert title.type == "heading" and title.section_path == ["Opening", "Slide 1: Harbor Lights Annual Review"]
    hidden = next(b for b in r.blocks if b.content == "Reserve fund covers 14 months")
    assert hidden.section_path[-1] == "Slide 6: Board appendix (hidden)" and hidden.format_metadata["hidden"]
    loc = title.source_location.model_dump()
    assert describe(loc) == "slide 1"
    loc = loc["regions"][0]
    assert loc["rects"] == [] and loc["box"] == [48.0, 21.6, 912.0, 108.0]
    viewer = json.loads(gzip.decompress(r.renditions[DECK_RENDITION]))
    assert viewer["rendered"] is False and len(viewer["slides"]) == 6
    assert viewer["slides"][3]["shapes"][1]["table_name"] == "slide 4 chart 1"
    assert viewer["slides"][1]["comments"][0]["author"] == "Mara Quint"
    assert PPTX.extent(r.page_count, m) == "6 slides"


def test_notes_comment_and_cell_locations(deck: Path) -> None:
    r = extract_pptx(deck, LIMITS)
    notes = next(b for b in r.blocks if b.format_metadata.get("part") == "notes" and b.page == 4)
    a = notes.content.index("winter")
    loc = _r(locate("pptx", notes.content, notes.page, notes.format_metadata, a, a + 6))
    assert (loc["part"], loc["char_start"], loc["char_end"], loc["slide"]) == ("notes", a, a + 6, 4)
    assert describe({"kind": "pptx", "regions": [loc]}) == "slide 4 notes"
    cm = next(b for b in r.blocks if b.format_metadata.get("part") == "comment" and b.page == 3)
    a = cm.content.index("gala")
    loc = _r(locate("pptx", cm.content, cm.page, cm.format_metadata, a, a + 4))
    assert loc["char_start"] == len("Bay region includes the ") and loc["comment"] == 0
    chart = next(b for b in r.blocks if b.type == "table" and b.format_metadata["part"] == "chart")
    a = chart.content.index("2950")
    loc = _r(locate("pptx", chart.content, None, chart.format_metadata, a, a + 4))
    assert loc["cells"] == [{"row_start": 5, "row_end": 5, "col_start": 2, "col_end": 2}]
    assert describe({"kind": "pptx", "regions": [loc]}) == "slide 4 chart, row 5"


# --- alignment with a render -----------------------------------------------------------------------------------


def _slides(*specs: SlideSpec) -> bytes:
    return make_pptx(list(specs))


def test_word_boxes_from_the_render(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = _slides(
        SlideSpec([Box("text", 100, 100, 400, 80, paras=["Revenue grew 18% to $4.2M", "Churn fell"])]),
        SlideSpec([Box("table", 100, 100, 400, 100, rows=[["Region", "Amount"], ["North", "$41,200"]])]),
    )
    _fake_render(
        monkeypatch,
        [
            _page(_t(110, 105, "Revenue grew 18% to $4.2M"), _t(110, 135, "Churn fell"), _t(110, 400, "Revenue")),
            _page(_t(110, 110, "Region"), _t(310, 110, "Amount"), _t(110, 160, "North"), _t(310, 160, "$41,200")),
        ],
    )
    r = extract_pptx(_write(tmp_path, data), LIMITS)
    assert r.metadata["rendered"] and r.metadata["unmatched_slides"] == [] and PDF_RENDITION in r.renditions
    b = r.blocks[0]
    words = b.format_metadata["words"]
    assert len(words) == 7
    for _, _, x0, y0, x1, y1 in words:  # every word inside the shape frame, top-left coordinates
        assert 100 <= x0 < x1 <= 500 and 100 <= y0 < y1 <= 180
    a = b.content.index("18%")
    loc = _r(locate("pptx", b.content, b.page, b.format_metadata, a, a + 3))
    assert len(loc["rects"]) == 1
    x0, y0, x1, y1 = loc["rects"][0]
    assert 200 < x0 < x1 < 300 and 105 <= y0 < y1 <= 128  # "Revenue grew " is ~115 pt of 18 pt Helvetica
    full = _r(locate("pptx", b.content, b.page, b.format_metadata, 0, len(b.content)))
    assert len(full["rects"]) == 2  # one per line
    t = next(b for b in r.blocks if b.type == "table")
    a = t.content.index("$41,200")
    loc = _r(locate("pptx", t.content, None, t.format_metadata, a, a + 7))
    assert loc["cells"] == [{"row_start": 2, "row_end": 2, "col_start": 1, "col_end": 1}]
    ((cx0, cy0, cx1, cy1),) = loc["rects"]
    assert 310 <= cx0 < cx1 < 420 and 160 <= cy0 < cy1 <= 183  # "$" descends below the baseline


def test_same_text_in_two_shapes_maps_to_each_frame(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = _slides(
        SlideSpec([Box("text", 50, 50, 300, 50, paras=["Total"]), Box("text", 50, 300, 300, 50, paras=["Total"])])
    )
    _fake_render(monkeypatch, [_page(_t(60, 310, "Total"), _t(60, 60, "Total"))])
    r = extract_pptx(_write(tmp_path, data), LIMITS)
    tops = [b.format_metadata["words"][0][3] for b in r.blocks]
    assert tops[0] < 120 and tops[1] > 300


def test_unmatched_text_keeps_the_frame_and_flags_the_slide(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = _slides(SlideSpec([Box("text", 100, 100, 600, 80, paras=["Visible words and 日本語 text"])]))
    _fake_render(monkeypatch, [_page(_t(110, 110, "Visible words and"), _t(330, 110, "text"))])
    r = extract_pptx(_write(tmp_path, data), LIMITS)
    b = r.blocks[0]
    assert r.metadata["unmatched_slides"] == [1]
    assert [b.content[w[0] : w[1]] for w in b.format_metadata["words"]] == ["Visible", "words", "and", "text"]
    a = b.content.index("日本語")
    loc = _r(locate("pptx", b.content, b.page, b.format_metadata, a, a + 3))
    assert loc["rects"] == [] and loc["box"] == [100.0, 100.0, 700.0, 180.0]  # the viewer highlights the frame
    assert json.loads(gzip.decompress(r.renditions[DECK_RENDITION]))["slides"][0]["unmatched"] is True


def test_page_count_mismatch_drops_the_render(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = _slides(SlideSpec([Box("title", paras=["One"])]), SlideSpec([Box("title", paras=["Two"])]))
    _fake_render(monkeypatch, [_page(_t(60, 60, "One"))])
    r = extract_pptx(_write(tmp_path, data), LIMITS)
    assert (r.metadata["rendered"], r.metadata["render_reason"]) == (False, "render_page_mismatch")
    assert PDF_RENDITION not in r.renditions
    monkeypatch.setattr(pptx_extractor, "render_pdf", lambda path: Rendered(b"%PDF-broken", "", "fake"))
    r = extract_pptx(_write(tmp_path, data), LIMITS)
    assert r.metadata["render_reason"] == "render_unreadable"


# --- citations and queries -------------------------------------------------------------------------------------


def test_citation_validates_against_the_ir(deck: Path) -> None:
    r = extract_pptx(deck, LIMITS)
    b = next(b for b in r.blocks if "12,480" in b.content)
    ev = {b.block_id: EvidenceBlock(b.block_id, "pptx", b.content, b.page, b.format_metadata, None)}
    v = validate_segment(
        "Volunteers logged 12,480 hours.", [{"block_id": b.block_id, "quote": "Volunteers logged 12,480 hours"}], ev, 90
    )
    assert v.ok and v.citations[0].location["kind"] == "pptx" and v.citations[0].ref == "slide 2"
    bad = validate_segment(
        "They logged 13,000 hours.", [{"block_id": b.block_id, "quote": "logged 13,000 hours"}], ev, 90
    )
    assert not bad.ok


def test_queries_over_tables_and_charts(deck: Path) -> None:
    r = extract_pptx(deck, LIMITS)
    assert PPTX_QUERIES.wanted(r.metadata)
    prompt = PPTX_QUERIES.plan_prompt(r.metadata, "Total meals in 2026?", [])
    assert 'path="slide 4 chart 1"' in prompt and 'chart_title="Meals served per quarter"' in prompt
    out = run_plan(deck, {"queries": [{"table": "slide 4 chart 1", "compute": "sum", "column": "2026"}]}, LIMITS)
    assert "9950" in out[0].content.replace(",", "")
    loc = out[0].source_location.model_dump()["regions"][0]
    assert loc["part"] == "chart" and loc["slide"] == 4 and loc["cells"]
    out = run_plan(deck, {"queries": [{"table": "Slide 3 Table 1", "compute": "sum", "column": "Donors"}]}, LIMITS)
    assert "1005" in out[0].content.replace(",", "") and out[0].block_id.startswith("pptxq:")
    assert run_plan(deck, {"queries": [{"table": "slide 9 table 1", "compute": "count"}]}, LIMITS) == []


def test_extraction_and_queries_run_in_the_sandbox(deck: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOFFICE_PATH", "/nonexistent/soffice")  # the child reads settings from the environment
    r = run_sandboxed(PPTX.extract, deck, LIMITS, timeout_s=60, mem_mb=1024)
    assert r.metadata["tables"][0]["path"] == "slide 3 table 1"
    out = run_sandboxed(PPTX_QUERIES.run, deck, {"queries": [{"compute": "count"}]}, LIMITS, timeout_s=60, mem_mb=1024)
    assert "Result: 3 rows" in out[0].content
    with pytest.raises(InvalidFile) as e:
        run_sandboxed(PPTX.extract, _write(tmp_path, b"PK\x03\x04 broken"), LIMITS, timeout_s=60, mem_mb=1024)
    assert e.value.code == "parse_failed"


# --- the renderer ----------------------------------------------------------------------------------------------


def test_render_timeout_stops_the_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "soffice"
    marker = tmp_path / "still-running"
    # Starts a grandchild, like soffice -> soffice.bin; both must be gone after the timeout.
    fake.write_text(f"#!/bin/sh\n(sleep 3; touch {marker}) &\nsleep 30\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(get_settings(), "soffice_path", str(fake))
    monkeypatch.setattr(get_settings(), "pptx_render_timeout_s", 1)
    assert soffice_path() == str(fake)
    got = render_pdf(_write(tmp_path, sample_deck()))
    assert (got.pdf, got.reason) == (None, "render_timeout")
    import time

    time.sleep(3.5)
    assert not marker.exists()


def test_failed_render_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "soffice"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(get_settings(), "soffice_path", str(fake))
    assert render_pdf(_write(tmp_path, sample_deck())).reason == "renderer_failed"


def _real_soffice() -> str | None:
    s = get_settings()
    old, s.soffice_path = s.soffice_path, os.environ.get("SOFFICE_PATH", "")
    try:
        return soffice_path()
    finally:
        s.soffice_path = old


@pytest.mark.skipif(_real_soffice() is None, reason="LibreOffice not installed")
def test_real_render(deck: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "soffice_path", _real_soffice() or "")
    r = extract_pptx(deck, LIMITS)
    m = r.metadata
    assert m["rendered"] and m["render_reason"] == "" and m["unmatched_slides"] == []
    assert r.renditions[PDF_RENDITION].startswith(b"%PDF")
    for b in r.blocks:
        loc = b.source_location.model_dump()["regions"][0]
        if loc["part"] != "slide" or b.type == "table" or b.content.startswith(("Picture:", "Chart:")):
            continue
        if b.content.startswith("Intake"):
            continue  # SmartArt: the test deck has no cached drawing to render
        x0, y0, x1, y1 = loc["box"]
        assert loc["rects"], b.content
        for rx0, ry0, rx1, ry1 in loc["rects"]:
            if "Rotated" in b.content:
                continue
            assert x0 - 6 <= rx0 < rx1 <= x1 + 6 and y0 - 6 <= ry0 < ry1 <= y1 + 6, (b.content, loc)


def test_eval_dataset_is_current(tmp_path: Path) -> None:
    import hashlib

    from backend.tests.pptxgen import eval_deck

    root = Path(__file__).resolve().parents[2] / "eval" / "datasets"
    meta = json.loads((root / "kittiwake_pptx_synthetic.meta.json").read_text())
    data = eval_deck()
    assert hashlib.sha256(data).hexdigest() == meta["document"]["sha256"]
    path = _write(tmp_path, data)
    cases = [json.loads(line) for line in (root / "kittiwake_pptx_synthetic.jsonl").read_text().splitlines()]
    assert sum(c["answerable"] for c in cases) >= 10
    for case in [c for c in cases if "gold_plan" in c]:
        text = " ".join(b.content for b in run_plan(path, case["gold_plan"], LIMITS))
        assert all(any(v in text for v in alts) for alts in case["must_contain"]), case["id"]
