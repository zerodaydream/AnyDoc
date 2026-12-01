"""Extraction progress: reported in the sandbox, forwarded on the result pipe, shown on the document while reading."""

import uuid
from pathlib import Path
from typing import Any

import pytest

from backend.extraction import progress
from backend.extraction.sandbox import run_sandboxed


def _work(steps: int) -> str:
    """Runs in the sandbox child (module-level so it pickles by reference)."""
    for i in range(1, steps + 1):
        progress.report(i / steps, f"step {i} of {steps}")
    return "done"


@pytest.fixture
def sink(monkeypatch: pytest.MonkeyPatch) -> Any:
    got: list[tuple[float, str]] = []
    monkeypatch.setattr(progress, "MIN_INTERVAL_S", 0.0)
    progress.attach(lambda f, label: got.append((f, label)))
    yield got
    progress.attach(None)


def test_report_is_a_no_op_outside_a_sandbox() -> None:
    progress.attach(None)
    progress.report(0.5, "nobody listens")  # must not raise


def test_report_throttles_but_always_sends_the_end(monkeypatch: pytest.MonkeyPatch) -> None:
    got: list[tuple[float, str]] = []
    progress.attach(lambda f, label: got.append((f, label)))
    try:
        for i in range(50):
            progress.report(i / 100, "busy")
        progress.report(1.5, "x" * 300)
    finally:
        progress.attach(None)
    assert len(got) == 2  # the first call, then the end (clamped, label cut)
    assert got[-1] == (1.0, "x" * 120)


def test_sandbox_forwards_progress_before_the_result() -> None:
    seen: list[tuple[float, str]] = []
    out = run_sandboxed(_work, 3, timeout_s=60, mem_mb=1024, on_progress=lambda f, label: seen.append((f, label)))
    assert out == "done"
    assert seen and seen[-1] == (1.0, "step 3 of 3")  # throttled in between, the end always arrives


def test_scanned_pdf_reports_each_scanned_page(tmp_path: Path, sink: list[tuple[float, str]]) -> None:
    from backend.extraction.formats.pdf.extractor import extract_pdf
    from backend.tests.ocrgen import FONT, scanned_pdf, text_page

    if not Path(FONT).exists():
        pytest.skip("needs the macOS Arial font")
    pages = [text_page([f"Scanned page number {n}"], size=(850, 1100))[0] for n in (1, 2)]
    path = tmp_path / "s.pdf"
    path.write_bytes(scanned_pdf(pages))
    extract_pdf(path, 500)
    labels = [label for _, label in sink]
    assert "Reading page 2 of 2" in labels
    assert "Reading scanned page 1 of 2" in labels and "Reading scanned page 2 of 2" in labels
    fractions = [f for f, _ in sink]
    assert fractions == sorted(fractions) and fractions[-1] == 1.0


@pytest.mark.usefixtures("database")
async def test_progress_shows_only_while_reading(client: Any) -> None:
    from backend.core.db import get_sessionmaker
    from backend.core.models import DocumentVersion
    from backend.ingestion.pipeline import set_state, show_progress
    from backend.tests.pdfgen import sample_report

    r = await client.post("/api/documents", params={"filename": "r.pdf"}, content=sample_report())
    vid = uuid.UUID(client.enqueued[-1])

    async def row() -> tuple[str, float, str | None]:
        async with get_sessionmaker()() as db:
            v = await db.get(DocumentVersion, vid)
            assert v is not None
            return v.status, round(v.progress, 3), v.stage_detail

    await show_progress(vid, 0.5, "Reading page 1 of 2")
    assert (await row())[2] != "Reading page 1 of 2"  # queued: not being read yet
    async with get_sessionmaker()() as db:
        await set_state(db, vid, "processing", progress=0.1, stage_detail="Reading the file")
    await show_progress(vid, 0.5, "Reading page 1 of 2")
    assert await row() == ("processing", 0.25, "Reading page 1 of 2")  # 0.1 + 0.3 * 0.5
    await show_progress(vid, 0.75, "Transcribing", end=0.8)
    assert (await row())[1] == 0.625  # a format with a wider reading band: 0.1 + 0.7 * 0.75
    await show_progress(vid, 0.2, "Reading page 0 of 2")
    assert (await row())[1] == 0.625  # never moves backwards
    async with get_sessionmaker()() as db:
        await set_state(db, vid, "indexing", progress=0.5, stage_detail="Indexing")
    await show_progress(vid, 1.0, "Read 2 pages")
    assert await row() == ("indexing", 0.5, "Indexing")  # a late report can't overwrite a later stage
    assert r.status_code == 201


def test_speech_recognition_gets_most_of_the_bar() -> None:
    from backend.extraction.registry import handler_for, read_end

    assert read_end(handler_for("audio")) == 0.8  # transcription is nearly all of an audio file's work
    assert read_end(handler_for("pdf")) == 0.4
