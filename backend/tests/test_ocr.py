"""M10: local OCR engine, layout, image format, scanned PDF pages, vision step (ADR-0013)."""

import gzip
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from rapidfuzz.distance import Levenshtein

from backend.core.errors import InvalidFile, TransientError
from backend.document_ir.models import ExtractLimits, ImageLocation, ImageRegion, IRBlock, VisionTask
from backend.extraction.formats.image.extractor import extract_image
from backend.extraction.formats.image.handler import ImageHandler
from backend.extraction.formats.image.locate import label_image, locate_image
from backend.extraction.formats.pdf.extractor import extract_pdf
from backend.extraction.registry import detect
from backend.grounding.validator import EvidenceBlock, validate_segment
from backend.llm.base import UnsupportedOption
from backend.llm.prompts import build_prompt
from backend.ocr import engine
from backend.ocr.layout import paragraphs
from backend.ocr.types import OcrLine, OcrWord
from backend.tests.ocrgen import FONT, save, scanned_pdf, scribble, text_page
from backend.tests.pdfgen import Page, Text, make_pdf

pytestmark = pytest.mark.skipif(not Path(FONT).exists(), reason="needs a test font to draw test pages")
LIMITS = ExtractLimits(max_pages=500, max_chars=2_000_000)
BODY = [
    "Invoice No. 4471-B issued by Kittiwake Lettings Ltd",
    "Rent for December 2026 is $1,250.00 including service charge",
    "Payment is due by 30/11/2026 to account 0042-7781",
]


def _write(tmp_path: Path, data: bytes, name: str) -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


def _text(blocks: list[IRBlock]) -> str:
    return " ".join(b.content for b in blocks if b.content and b.type not in ("figure", "handwriting"))


# --- engine ---------------------------------------------------------------------------------------------------------


def test_reads_text_with_word_boxes() -> None:
    img, placed = text_page(BODY)
    page = engine.read_image(img)
    got = " ".join(p.spans()[0] for p in page.paragraphs)
    assert Levenshtein.normalized_distance(" ".join(BODY), got) < 0.01
    words = {w.text: w for p in page.paragraphs for ln in p.lines for w in ln.words}
    # "$1,250.00" sits inside its drawn line, at roughly the right place along it
    line = placed[1].box
    w = words["$1,250.00"].box
    assert line[0] < w[0] < w[2] <= line[2] + 4 and line[1] - 8 <= w[1] and w[3] <= line[3] + 8
    assert all(0.0 <= w.conf <= 1.0 for w in words.values())


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_rotated_page_is_read_and_boxes_stay_in_input_frame(turn: int) -> None:
    img, _ = text_page(BODY[:2], size=(1100, 400))
    turned = img.rotate(turn, expand=True)  # PIL turns counter-clockwise
    page = engine.read_image(turned)
    assert page.rotation == (360 - turn) % 360  # reported clockwise
    assert Levenshtein.normalized_distance(" ".join(BODY[:2]), " ".join(p.spans()[0] for p in page.paragraphs)) < 0.02
    for p in page.paragraphs:
        x0, y0, x1, y1 = p.box
        assert 0 <= x0 < x1 <= turned.width and 0 <= y0 < y1 <= turned.height
        tall = (y1 - y0) > (x1 - x0)
        assert tall == (turn in (90, 270))  # lines run vertically in a sideways input


def test_wide_lines_are_split_at_gaps() -> None:
    gray = Image.new("L", (1000, 20), 255)
    for x in range(0, 1000, 100):  # ink blocks 0-60, 100-160, ...: blank runs of 40 px between them
        gray.paste(0, (x, 2, x + 60, 18))
    import numpy as np

    spans = engine._spans(np.asarray(gray), 240)
    assert spans[0][0] == 0 and spans[-1][1] == 1000 and all(b - a <= 240 for a, b in spans)
    assert all(not 0 <= (cut % 100) < 60 for _, cut in spans[:-1])  # every cut falls in a gap, never in ink


def test_signature_ink_is_unread_and_big_picture_is_a_figure() -> None:
    img, _ = text_page(["Signed for the landlord:"], size=(1200, 900))
    sig = scribble(img, 80, 260)
    img.paste((30, 90, 160), (600, 450, 1100, 850))  # a large solid "photo"
    page = engine.read_image(img)
    assert any(r[0] <= sig[0] + 20 and r[2] >= sig[2] - 20 for r in page.unread)
    assert any(r[0] <= 610 and r[2] >= 1090 for r in page.figures)
    assert not page.blank


def test_blank_page() -> None:
    page = engine.read_image(Image.new("RGB", (800, 600), (240, 240, 240)))
    assert page.blank and not page.paragraphs and not page.unread


# --- layout ---------------------------------------------------------------------------------------------------------


def _line(x0: float, y0: float, x1: float, y1: float, text: str) -> OcrLine:
    return OcrLine([OcrWord(text, 0.99, (x0, y0, x1, y1))], (x0, y0, x1, y1), 0.99)


def test_two_columns_read_left_column_first() -> None:
    lines = [_line(50, 100 + 30 * i, 450, 120 + 30 * i, f"L{i}") for i in range(4)]
    lines += [_line(600, 100 + 30 * i, 1000, 120 + 30 * i, f"R{i}") for i in range(4)]
    order = [ln.words[0].text for p in paragraphs(lines) for ln in p.lines]
    assert order == ["L0", "L1", "L2", "L3", "R0", "R1", "R2", "R3"]


def test_table_rows_read_across() -> None:
    lines = [
        _line(50 + 300 * c, 100 + 60 * r, 200 + 300 * c, 120 + 60 * r, f"r{r}c{c}") for r in range(3) for c in range(3)
    ]
    order = [ln.words[0].text for p in paragraphs(lines) for ln in p.lines]
    assert order == [f"r{r}c{c}" for r in range(3) for c in range(3)]


def test_heading_detected_by_size() -> None:
    lines = [_line(50, 40, 500, 90, "Title"), _line(50, 120, 600, 140, "body one"), _line(50, 145, 600, 165, "two")]
    ps = paragraphs(lines)
    assert ps[0].heading and not ps[1].heading and len(ps[1].lines) == 2


# --- image format ---------------------------------------------------------------------------------------------------


def test_png_extracts_blocks_vision_tasks_and_renditions(tmp_path: Path) -> None:
    img, _ = text_page(BODY + ["Signature:"], heading="Kittiwake Lettings")
    scribble(img, 260, 470)
    r = extract_image(_write(tmp_path, save(img, "PNG"), "a.png"), LIMITS)
    assert r.blocks[0].type == "heading" and r.blocks[0].content == "Kittiwake Lettings"
    assert "$1,250.00" in _text(r.blocks)
    body = next(b for b in r.blocks if "$1,250.00" in b.content)
    assert isinstance(body.source_location, ImageLocation)
    rect = body.source_location.regions[0].rects[0]
    assert all(0 <= v <= 1 for v in rect) and body.confidence and body.confidence > 0.8
    assert body.section_path == ["Kittiwake Lettings"]
    reads = [t for t in r.vision if t.task == "read"]
    assert reads and "Signature" in reads[0].context  # the nearby label goes along as context
    assert reads[0].block.content == "" and reads[0].block.format_metadata["rect"]
    assert [b.ordinal for b in r.blocks] == list(range(len(r.blocks)))
    assert r.renditions["page-1.webp"][:4] == b"RIFF"
    ocr = json.loads(gzip.decompress(r.renditions["ocr.json"]))
    assert ocr["pages"][0]["w"] == img.width and ocr["pages"][0]["lines"][0]["words"][0][0] == "Kittiwake"


def test_photo_without_text_gets_one_describe_task(tmp_path: Path) -> None:
    img = Image.new("RGB", (900, 600), (20, 110, 60))
    img.paste((230, 200, 40), (300, 150, 600, 450))
    r = extract_image(_write(tmp_path, save(img, "JPEG"), "p.jpg"), LIMITS)
    assert [t.task for t in r.vision] == ["describe"] and [b.type for b in r.blocks] == ["figure"]


def test_exif_rotation_is_applied(tmp_path: Path) -> None:
    img, _ = text_page(BODY[:1], size=(1100, 300))
    exif = Image.Exif()
    exif[0x0112] = 6  # stored turned; viewers rotate 90° clockwise to show it
    data = save(img.rotate(90, expand=True), "JPEG", exif=exif.tobytes())
    r = extract_image(_write(tmp_path, data, "e.jpg"), LIMITS)
    assert r.metadata["pages"][0] == {"w": 1100, "h": 300, "rotation": 0}
    assert "Kittiwake" in _text(r.blocks)


def test_transparent_png_is_flattened_onto_white(tmp_path: Path) -> None:
    img, _ = text_page(BODY[:1], size=(1100, 200))
    alpha = img.convert("L").point(lambda v: 255 if v < 128 else 0)
    rgba = Image.new("RGBA", img.size, (0, 0, 0, 0))
    rgba.putalpha(alpha)  # black text on a clear background
    r = extract_image(_write(tmp_path, save(rgba, "PNG"), "t.png"), LIMITS)
    assert "Kittiwake" in _text(r.blocks)


def test_multipage_tiff_reads_every_page(tmp_path: Path) -> None:
    a, _ = text_page(["First page says Heron"], size=(900, 200))
    b, _ = text_page(["Second page says Wren"], size=(900, 200))
    data = save(a, "TIFF", save_all=True, append_images=[b])
    r = extract_image(_write(tmp_path, data, "m.tiff"), LIMITS)
    assert r.page_count == 2 and {"page-1.webp", "page-2.webp"} <= set(r.renditions)
    wren = next(b for b in r.blocks if "Wren" in b.content)
    assert wren.page == 2 and wren.source_location.regions[0].page == 2  # type: ignore[union-attr]


def test_heic_is_decoded(tmp_path: Path) -> None:
    data = (Path(__file__).parent / "fixtures" / "receipt.heic").read_bytes()
    assert detect("photo.HEIC", data[:16]).name == "image"
    r = extract_image(_write(tmp_path, data, "r.heic"), LIMITS)
    assert r.metadata["image_format"] == "HEIF" and "Heron" in _text(r.blocks)


@pytest.mark.parametrize("fmt,name", [("GIF", "a.gif"), ("WEBP", "a.webp"), ("BMP", "a.bmp")])
def test_other_formats(tmp_path: Path, fmt: str, name: str) -> None:
    img, _ = text_page(BODY[:1], size=(1100, 200))
    data = save(img if fmt != "GIF" else img.convert("P"), fmt)
    assert detect(name, data[:16]).name == "image"
    assert "Kittiwake" in _text(extract_image(_write(tmp_path, data, name), LIMITS).blocks)


def test_bad_images_fail_gracefully(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(InvalidFile) as e:
        extract_image(_write(tmp_path, b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "bad.png"), LIMITS)
    assert e.value.code == "malformed_image"
    from backend.extraction.formats.image import extractor

    monkeypatch.setattr(extractor, "MAX_PIXELS", 10_000)
    with pytest.raises(InvalidFile) as e:
        extract_image(_write(tmp_path, save(Image.new("RGB", (400, 400), "white"), "PNG"), "big.png"), LIMITS)
    assert e.value.code == "image_too_large"
    a = Image.new("RGB", (50, 50), "white")
    with pytest.raises(InvalidFile) as e:
        extract_image(
            _write(tmp_path, save(a, "TIFF", save_all=True, append_images=[a, a]), "m.tif"),
            ExtractLimits(max_pages=2, max_chars=10),
        )
    assert e.value.code == "too_many_pages"


def test_detection() -> None:
    h = ImageHandler()
    assert h.sniff(b"\xff\xd8\xff\xe0") and h.sniff(b"RIFF\x00\x00\x00\x00WEBPVP8 ") and h.sniff(b"II*\x00")
    assert h.sniff(b"\x00\x00\x00\x18ftypheic") and not h.sniff(b"\x00\x00\x00\x18ftypisom")  # MP4 is not HEIC
    with pytest.raises(InvalidFile) as e:
        detect("photo.png", b"%PDF-1.7")
    assert e.value.code == "type_mismatch"


def test_locate_and_label() -> None:
    meta = {"words": [[0, 5, 0.1, 0.1, 0.2, 0.15], [6, 11, 0.21, 0.1, 0.3, 0.15], [12, 16, 0.1, 0.2, 0.18, 0.25]]}
    loc = locate_image("Hello world next", 1, meta, 0, 16)
    assert loc.regions[0].rects == [[0.1, 0.1, 0.3, 0.15], [0.1, 0.2, 0.18, 0.25]]  # one rect per line
    assert label_image(loc.model_dump()) == "the image"
    assert label_image(ImageLocation(regions=[ImageRegion(page=3, rects=[])]).model_dump()) == "page 3"


# --- scanned PDF ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("rotate", [0, 90])
def test_scanned_pdf_page_is_ocrd_into_user_space(tmp_path: Path, rotate: int) -> None:
    img, placed = text_page(BODY, size=(1275, 1650), pt=32)  # 612x792 pt at ~150 dpi
    r = extract_pdf(_write(tmp_path, scanned_pdf([img], rotate=rotate), "s.pdf"), 500)
    assert r.metadata["ocr"]["pages"][0]["page"] == 1 and "$1,250.00" in _text(r.blocks)
    b = next(b for b in r.blocks if "$1,250.00" in b.content)
    assert b.confidence and b.format_metadata["ocr"]
    s = b.content.index("$1,250.00")
    word = next(w for w in b.format_metadata["words"] if w[0] == s)
    _, _, left, bottom, right, top = word
    # Drawn at pixel box -> points: x * 612/1275, y flipped from the top. /Rotate doesn't change user space.
    px = placed[1].box
    k = 612 / 1275
    assert left > px[0] * k and right < px[2] * k + 2
    assert 792 - px[3] * k - 6 < bottom < top < 792 - px[1] * k + 6


def test_mixed_pdf_keeps_native_text_and_ocrs_the_scan(tmp_path: Path) -> None:
    native = make_pdf([Page([Text(72, 700, 12, "Native page about Heron Quay")])])
    import pypdfium2 as pdfium

    img, _ = text_page(["Scanned page about Wren Street"], size=(1275, 1650))
    doc = pdfium.PdfDocument(native)
    doc.import_pages(pdfium.PdfDocument(scanned_pdf([img])))
    path = tmp_path / "mixed.pdf"
    doc.save(path)
    r = extract_pdf(path, 500)
    assert [p["page"] for p in r.metadata["ocr"]["pages"]] == [2]
    assert next(b for b in r.blocks if "Heron" in b.content).confidence is None  # native text: no OCR confidence
    assert next(b for b in r.blocks if "Wren" in b.content).page == 2


def test_text_only_scan_costs_no_vision_calls(tmp_path: Path) -> None:
    # Sparse text on a big page used to trigger a whole-page description (12 calls for a 12-page scan).
    img, _ = text_page(BODY, size=(1275, 1650))
    r = extract_pdf(_write(tmp_path, scanned_pdf([img]), "t.pdf"), 500)
    assert "$1,250.00" in _text(r.blocks) and r.vision == []


def test_blank_pdf_page_has_no_text_and_no_vision_call(tmp_path: Path) -> None:
    r = extract_pdf(_write(tmp_path, make_pdf([Page([])]), "blank.pdf"), 500)
    assert r.blocks == [] and r.vision == [] and r.metadata["pages_without_text"] == [1]


def test_sparse_native_page_is_not_ocrd(tmp_path: Path) -> None:
    r = extract_pdf(_write(tmp_path, make_pdf([Page([Text(72, 700, 24, "Chapter 1")])]), "c.pdf"), 500)
    assert "ocr" not in r.metadata and r.blocks[0].content == "Chapter 1"


# --- vision step ----------------------------------------------------------------------------------------------------


def _task(kind: str, rect: list[float] | None = None) -> VisionTask:
    block = IRBlock(
        block_id=f"img:1:{kind}",
        ordinal=3,
        type="figure" if kind == "describe" else "handwriting",
        content="",
        page=1,
        source_location=ImageLocation(regions=[ImageRegion(page=1, rects=[rect or [0.1, 0.2, 0.5, 0.3]])]),
        format_metadata={"origin": "vision", "rect": rect or [0.1, 0.2, 0.5, 0.3]},
    )
    return VisionTask(task="describe" if kind == "describe" else "read", block=block, image=b"\xff\xd8", context="x")


async def test_vision_fills_placeholders_with_a_word_box() -> None:
    from backend.vision.service import fill

    blocks, summary = await fill([_task("describe"), _task("read")])
    assert summary["done"] == 2 and summary["requested"] == 2
    read = next(b for b in blocks if b.type == "handwriting")
    assert read.content == "Approved by the board" and read.format_metadata["vision_kind"] == "handwriting"
    assert read.format_metadata["words"] == [[0, 21, 0.1, 0.2, 0.5, 0.3]]  # locators work on vision blocks too
    loc = locate_image(read.content, 1, read.format_metadata, 0, 8)
    assert loc.regions[0].rects == [[0.1, 0.2, 0.5, 0.3]]


@pytest.mark.parametrize(
    "out,want",
    [
        ({"kind": "signature", "text": "J. Okafor"}, "Signature (appears to read: J. Okafor)"),
        ({"kind": "signature", "text": ""}, "Signature (name not legible)"),
        ({"kind": "stamp", "text": "PAID 30 NOV"}, "Stamp: PAID 30 NOV"),
        ({"kind": "checkbox", "text": "checked  I agree"}, "Checkbox: checked I agree"),
        ({"kind": "illegible", "text": ""}, None),
    ],
)
async def test_reading_kinds_become_labelled_text(
    monkeypatch: pytest.MonkeyPatch, out: dict[str, str], want: str | None
) -> None:
    from backend.llm.providers.fake import FakeProvider
    from backend.vision.service import fill

    async def see(self: Any, *a: Any, **k: Any) -> str:
        return json.dumps(out)

    monkeypatch.setattr(FakeProvider, "see", see)
    blocks, summary = await fill([_task("read")])
    assert [b.content for b in blocks] == ([want] if want else [])
    assert summary["empty"] == (0 if want else 1)


async def test_vision_errors_never_fail_the_document(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.llm.providers.fake import FakeProvider
    from backend.vision.service import fill

    calls = 0

    async def flaky(self: Any, *a: Any, **k: Any) -> str:
        nonlocal calls
        calls += 1
        raise TransientError("429") if calls == 1 else UnsupportedOption("no images")

    monkeypatch.setattr(FakeProvider, "see", flaky)
    monkeypatch.setenv("VISION_CONCURRENCY", "1")
    from backend.core.config import get_settings

    get_settings.cache_clear()
    try:
        blocks, summary = await fill([_task("read"), _task("read"), _task("read")])
    finally:
        get_settings.cache_clear()
    assert (
        blocks == [] and summary["failed"] == 1 and summary["skipped"] == 2 and summary["reason"] == "model_unsupported"
    )


async def test_vision_cap_and_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings
    from backend.vision.service import fill

    monkeypatch.setenv("VISION_MAX_CALLS", "1")
    get_settings.cache_clear()
    try:
        blocks, summary = await fill([_task("read"), _task("describe")])
        assert len(blocks) == 1 and summary["skipped"] == 1
        monkeypatch.setenv("VISION_ENABLED", "false")
        get_settings.cache_clear()
        blocks, summary = await fill([_task("read")])
        assert blocks == [] and summary["reason"] == "disabled"
    finally:
        get_settings.cache_clear()


def test_vision_citations_are_flagged_and_labelled_in_the_prompt() -> None:
    meta = {"origin": "vision", "vision_kind": "signature", "words": [[0, 38, 0.1, 0.2, 0.5, 0.3]]}
    content = "Signature (appears to read: J. Okafor)"
    block = EvidenceBlock("img:1:ink0", "image", content, 1, meta, None)
    verdict = validate_segment(
        "Signed.", [{"block_id": "b0", "quote": "appears to read: J. Okafor"}], {"b0": block}, 90
    )
    assert "ai_vision" in verdict.citations[0].flags and verdict.citations[0].ref == "the image"

    class B:
        block_id = "img:1:ink0"
        section_path: list[str] = []
        source_location = {"kind": "image", "regions": [{"page": 1, "rects": []}]}

        def __init__(self) -> None:
            self.content, self.format_metadata = content, meta

    assert 'origin="ai_vision"' in build_prompt("who signed?", [("b0", B())], [])


def _sized_line(text: str, y: float, h: float) -> OcrLine:
    return OcrLine([OcrWord(t, 1.0, (70.0, y, 300.0, y + h)) for t in text.split()], (70.0, y, 300.0, y + h), 1.0)


def test_slide_heading_is_measured_against_the_other_lines() -> None:
    # Three lines (73, 48, 56 px, as Noto Sans draws a slide): the median of all three (56) would hide the heading.
    paras = paragraphs(
        [
            _sized_line("Revenue", 60, 73),
            _sized_line("Q3 revenue: 4.2 million", 200, 48),
            _sized_line("Up 18% on Q2", 280, 56),
        ]
    )
    assert [p.heading for p in paras] == [True, False]
    assert not paragraphs([_sized_line("Alone", 60, 73)])[0].heading


def test_stray_ink_one_line_tall_is_kept_but_a_rule_is_not() -> None:
    import numpy as np

    gray = np.full((400, 800), 255, dtype=np.uint8)
    gray[100:146, 100:460] = 0  # a mark about one line (46 px) tall: a small signature
    gray[300:304, 100:700] = 0  # a thin rule
    blobs = engine._stray_ink(gray, [], 46.0)
    assert len(blobs) == 1 and blobs[0][0] <= 100 and blobs[0][2] >= 460


def test_wide_short_signature_on_a_small_image_is_a_mark_not_a_figure() -> None:
    # 460 x 60 of ink on a 1200 x 600 image covers more than FIGURE_SHARE, but it is only ~2 lines tall.
    img, _ = text_page(["Board minutes for 30 November 2026", "Signature:"], size=(1200, 600))
    sig = scribble(img, 260, 190, width=460)
    page = engine.read_image(img)
    assert not page.figures
    assert any(r[0] <= sig[0] + 20 and r[2] >= sig[2] - 20 for r in page.unread)
