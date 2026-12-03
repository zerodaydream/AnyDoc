"""Upload screening: samples from each format, the threshold, and what a refused file leaves behind (nothing)."""

import io
import uuid
import zipfile
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from backend.core.errors import InvalidFile
from backend.extraction.formats.pdf.extractor import extract_pdf
from backend.extraction.ooxml import media_pictures
from backend.moderation import classifier, samples
from backend.moderation.screen import BLOCKED, screen
from backend.tests.pdfgen import Page, Text, make_pdf


def _png(size: tuple[int, int] = (300, 200), colour: tuple[int, int, int] = (200, 120, 90)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, colour).save(buf, "PNG")
    return buf.getvalue()


def _with_media(docx: bytes, media: dict[str, bytes]) -> bytes:
    """The same package with extra parts in word/media (the screen reads media parts by name)."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(docx)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            dst.writestr(info, src.read(info))
        for name, data in media.items():
            dst.writestr(f"word/media/{name}", data)
    return out.getvalue()


# --- samples ---------------------------------------------------------------------------------------------------------


def test_sample_is_a_small_jpeg_and_tiny_pictures_are_skipped() -> None:
    s = samples.sample(Image.new("RGB", (2000, 1000), "red"))
    assert s is not None and s[:3] == b"\xff\xd8\xff"
    assert max(Image.open(io.BytesIO(s)).size) == samples.SIDE
    assert samples.sample(Image.new("RGB", (40, 400), "red")) is None  # a rule or bullet


def test_from_bytes_skips_vector_and_damaged_pictures() -> None:
    assert samples.from_bytes(_png()) is not None
    assert samples.from_bytes(b"\x01\x00\x00\x00EMF data") is None  # not a raster picture
    assert samples.from_bytes(b"\x89PNG\r\n\x1a\n broken") is None


def test_spread_keeps_at_most_the_limit_evenly() -> None:
    items = [bytes([i]) for i in range(10)]
    assert samples.spread([*items, None], 20) == items
    assert samples.spread(items, 5) == [items[0], items[2], items[4], items[6], items[8]]


# --- formats ---------------------------------------------------------------------------------------------------------


def test_office_media_pictures_are_sampled(tmp_path: Path) -> None:
    from backend.tests.docxgen import sample_agreement

    path = tmp_path / "a.docx"
    path.write_bytes(_with_media(sample_agreement(), {"image1.png": _png(), "image2.emf": b"\x01\x00\x00\x00"}))
    assert len(media_pictures(path)) == 1


def test_pdf_pages_with_pictures_are_sampled(tmp_path: Path) -> None:
    import pypdfium2 as pdfium

    from backend.tests.ocrgen import scanned_pdf

    native = make_pdf([Page([Text(72, 700, 12, "A text page with no pictures")])])
    doc = pdfium.PdfDocument(native)
    doc.import_pages(pdfium.PdfDocument(scanned_pdf([Image.new("RGB", (1275, 1650), (90, 140, 200))])))
    path = tmp_path / "mixed.pdf"
    doc.save(path)
    r = extract_pdf(path, 500)
    assert len(r.pictures) == 1  # the scanned page's image; the text page has none


# --- screen ----------------------------------------------------------------------------------------------------------


async def test_screen_blocks_at_the_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    threshold = get_settings().moderation_threshold
    monkeypatch.setattr(classifier, "scores", lambda s: [0.01, threshold])
    with pytest.raises(InvalidFile) as e:
        await screen([b"a", b"b"])
    assert e.value.code == BLOCKED
    monkeypatch.setattr(classifier, "scores", lambda s: [threshold - 0.01] * len(s))
    await screen([b"a", b"b"])  # under the threshold: passes


async def test_screen_skips_files_without_pictures_and_when_off(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    def boom(s: list[bytes]) -> list[float]:
        raise AssertionError("classifier should not run")

    monkeypatch.setattr(classifier, "scores", boom)
    await screen([])
    monkeypatch.setattr(get_settings(), "moderation_enabled", False)
    await screen([b"a"])


# --- pipeline and API ------------------------------------------------------------------------------------------------


async def _blocked_upload(client: Any, data: bytes, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    from backend.ingestion import pipeline

    async def no_vision(*a: object, **k: object) -> object:
        raise AssertionError("a refused file must not reach the vision model")

    monkeypatch.setattr(pipeline, "fill_vision", no_vision)
    monkeypatch.setattr(classifier, "scores", lambda s: [0.99] * len(s))
    r = await client.post("/api/documents", params={"filename": "explicit-name.docx"}, content=data)
    assert r.status_code == 201, r.text
    await pipeline.ingest(uuid.UUID(client.enqueued[-1]))
    out: dict[str, Any] = r.json()
    return out


@pytest.mark.usefixtures("database")
async def test_refused_file_keeps_nothing(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy import func, select

    from backend.core.db import get_sessionmaker
    from backend.core.models import AuditLog, Block, DocumentVersion
    from backend.storage import get_storage
    from backend.tests.docxgen import sample_agreement

    data = _with_media(sample_agreement(), {f"{uuid.uuid4().hex}.png": _png()})  # bytes no other test stores
    doc = await _blocked_upload(client, data, monkeypatch)
    got = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert got["status"] == "failed" and got["error"]["code"] == BLOCKED
    assert "explicit-name" not in str(got)
    assert doc["id"] not in [d["id"] for d in (await client.get("/api/documents")).json()]
    assert (await client.get(f"/api/documents/{doc['id']}/file")).status_code == 404
    assert (await client.post(f"/api/documents/{doc['id']}/retry")).status_code == 409
    async with get_sessionmaker()() as db:
        v = (await db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == doc["id"]))).one()
        assert v.filename == "blocked" and v.meta == {}
        assert await db.scalar(select(func.count()).select_from(Block).where(Block.version_id == v.id)) == 0
        actions = list(await db.scalars(select(AuditLog.action).where(AuditLog.target == doc["id"])))
        assert "document.blocked" in actions
    assert not await get_storage().exists(v.storage_key)

    # The open conversation then deletes it, as the frontend does after its dialog.
    sid = (await client.post("/api/sessions", json={"document_id": doc["id"]})).json()["id"]
    r = await client.delete(f"/api/sessions/{sid}")
    assert r.status_code == 200 and r.json() == {"document_deleted": True}


@pytest.mark.usefixtures("database")
async def test_refused_copy_of_a_kept_file_leaves_the_original(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.ingestion.pipeline import ingest
    from backend.storage import get_storage
    from backend.tests.docxgen import sample_agreement

    data = _with_media(sample_agreement(), {f"{uuid.uuid4().hex}.png": _png()})
    kept = (await client.post("/api/documents", params={"filename": "a.docx"}, content=data)).json()
    await ingest(uuid.UUID(client.enqueued[-1]))  # scored clean by the default test classifier
    assert (await client.get(f"/api/documents/{kept['id']}")).json()["status"] == "ready"
    await _blocked_upload(client, data, monkeypatch)  # e.g. after a threshold change
    assert (await client.get(f"/api/documents/{kept['id']}/file")).status_code == 200
    from sqlalchemy import select

    from backend.core.db import get_sessionmaker
    from backend.core.models import DocumentVersion

    async with get_sessionmaker()() as db:
        key = await db.scalar(select(DocumentVersion.storage_key).where(DocumentVersion.document_id == kept["id"]))
    assert key and await get_storage().exists(key)


def test_scores_feed_the_model_normalised_pixels_and_read_the_nsfw_column(monkeypatch: pytest.MonkeyPatch) -> None:
    import numpy as np

    seen: list[Any] = []

    class FakeSession:
        def get_inputs(self) -> list[Any]:
            return [type("I", (), {"name": "pixel_values"})()]

        def run(self, _: object, feed: dict[str, Any]) -> list[Any]:
            x = feed["pixel_values"]
            seen.append(x)
            return [np.tile(np.array([[0.0, np.log(3.0)]], dtype=np.float32), (len(x), 1))]  # softmax -> 0.75 nsfw

    monkeypatch.undo()  # the real `scores`, not conftest's stub
    monkeypatch.setattr(classifier, "_session", lambda: FakeSession())
    pics = [s for s in (samples.sample(Image.new("RGB", (400, 300), c)) for c in ("white", "black")) if s]
    assert classifier.scores(pics) == pytest.approx([0.75, 0.75])
    x = seen[0]
    assert x.shape == (2, 3, 224, 224) and x.dtype == np.float32
    assert x[0].min() > 0.95 and x[1].max() < -0.95  # white -> +1, black -> -1


def test_animation_frames_after_the_first_are_screened(tmp_path: Path) -> None:
    from backend.document_ir.models import ExtractLimits
    from backend.extraction.formats.image.extractor import extract_image

    frames = [Image.new("RGB", (200, 200), (i * 40, 80, 120)) for i in range(5)]
    path = tmp_path / "a.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=100)
    r = extract_image(path, ExtractLimits(max_pages=500, max_chars=2_000_000))
    assert len(r.pictures) == 5


@pytest.mark.usefixtures("database")
async def test_pictures_only_word_file_is_screened_not_refused_as_empty(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.storage import get_storage
    from backend.tests.docxgen import make_docx

    data = _with_media(make_docx(""), {f"{uuid.uuid4().hex}.png": _png()})
    doc = await _blocked_upload(client, data, monkeypatch)
    got = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert got["error"]["code"] == BLOCKED
    from sqlalchemy import select

    from backend.core.db import get_sessionmaker
    from backend.core.models import DocumentVersion

    async with get_sessionmaker()() as db:
        key = await db.scalar(select(DocumentVersion.storage_key).where(DocumentVersion.document_id == doc["id"]))
    assert key and not await get_storage().exists(key)
