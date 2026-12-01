"""Owner corrections to an audio transcript: rebuilt blocks keep recogniser word indices; the API swaps the index."""

import gzip
import json
import shutil
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from backend.core.errors import AppError
from backend.corrections.service import Edit, merge
from backend.document_ir.models import AudioLocation
from backend.extraction.formats.audio.corrections import correct
from backend.extraction.formats.audio.locate import locate_audio

# transcript.json as the extractor writes it: words numbered 0-4 then 5-9 across paragraphs.
SOURCE = gzip.compress(
    json.dumps(
        {
            "duration": 6000,
            "speakers": 2,
            "language": "en",
            "paragraphs": [
                {
                    "speaker": 0,
                    "words": [
                        ["Harker", 0, 300, 0.5],
                        ["Scarves,", 350, 700, 0.8],
                        ["how", 750, 900, 1],
                        ["can", 950, 1100, 1],
                        ["I", 1150, 1200, 1],
                    ],
                },  # fmt: skip
                {
                    "speaker": 1,
                    "words": [
                        ["The", 3000, 3200, 1],
                        ["order", 3250, 3600, 1],
                        ["is", 3650, 3800, 1],
                        ["19406.", 3850, 4600, 0.6],
                        ["Um", 4700, 4900, 0.9],
                    ],
                },  # fmt: skip
            ],
        }
    ).encode()
)


def test_corrections_rebuild_blocks_on_recogniser_word_indices() -> None:
    edits = [
        {"start": 0, "end": 2, "text": "Parker  Scarfs,"},  # two words -> two words, whitespace tidied
        {"start": 8, "end": 9, "text": "one nine four oh six."},  # one word -> a phrase
        {"start": 9, "end": 10, "text": ""},  # removed
    ]
    kept, blocks = correct(SOURCE, edits, {1: "Anna"})
    assert [e["text"] for e in kept] == ["Parker Scarfs,", "one nine four oh six.", ""]
    assert [b.content for b in blocks] == [
        "Speaker 1: Parker Scarfs, how can I",
        "Anna: The order is one nine four oh six.",
    ]
    assert blocks[1].format_metadata["speaker"] == "Anna"
    words = blocks[1].format_metadata["words"]
    assert words[-1][2:] == [3850, 4600, 8, 9]  # the phrase keeps the corrected word's time and index
    assert isinstance(blocks[0].source_location, AudioLocation)
    assert blocks[0].source_location.regions[0].word_end == 5
    # A citation of corrected text maps back to the recogniser's words and times.
    c = blocks[0].content
    loc = locate_audio(c, None, blocks[0].format_metadata, c.index("Parker"), c.index("Scarfs,") + 7)
    assert (loc.regions[0].word_start, loc.regions[0].word_end, loc.regions[0].start_ms) == (0, 2, 0)
    assert blocks[0].confidence is not None and blocks[0].confidence > 0.8  # the owner's words aren't guesses


def test_a_correction_that_restores_the_words_is_dropped() -> None:
    kept, blocks = correct(SOURCE, [{"start": 2, "end": 4, "text": "how can"}], {})
    assert kept == [] and blocks[0].content == "Speaker 1: Harker Scarves, how can I"


@pytest.mark.parametrize(
    ("edits", "names", "code"),
    [
        ([{"start": 4, "end": 6, "text": "x"}], {}, "bad_range"),  # crosses a paragraph
        ([{"start": 0, "end": 1, "text": "x" * 201}], {}, "too_long"),
        ([{"start": 0, "end": 2, "text": "a"}, {"start": 1, "end": 3, "text": "b"}], {}, "overlap"),
        ([], {2: "Nobody"}, "bad_speaker"),  # only two voices
        ([], {0: "x" * 41}, "bad_speaker"),
    ],
)
def test_bad_corrections_are_refused(edits: list[dict[str, Any]], names: dict[int, str], code: str) -> None:
    with pytest.raises(AppError) as e:
        correct(SOURCE, edits, names)
    assert e.value.code == code


def test_merge_replaces_covered_edits_undoes_and_refuses_partial_overlap() -> None:
    cur = [{"start": 0, "end": 1, "text": "a"}, {"start": 3, "end": 4, "text": "b"}]
    got = merge(cur, [Edit(start=0, end=2, text="wide")], {3})
    assert got == [{"start": 0, "end": 2, "text": "wide"}]  # covered edit replaced, the other undone
    with pytest.raises(AppError, match="overlaps"):
        merge([{"start": 0, "end": 3, "text": "x"}], [Edit(start=2, end=5, text="y")], set())


async def test_corrections_api_reindexes_cites_names_and_refuses_stale(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    import backend.ingestion.pipeline as pipeline
    from backend.core.db import get_sessionmaker
    from backend.core.models import Block
    from backend.indexing import embeddings
    from backend.tests.audiogen import FakeDiarizer, FakeRecogniser, energy_spans, tones
    from backend.tests.test_api import _ready, _sse
    from backend.transcription import diarize, engine, models
    from backend.transcription.types import SpeakerTurn

    monkeypatch.setattr(pipeline, "run_sandboxed", lambda fn, *a, **kw: fn(*a))
    monkeypatch.setattr(engine, "speech_spans", energy_spans)
    rec = FakeRecogniser(["Harker Scarves, how can I help?", "The deposit was paid by Heron Quay."])
    monkeypatch.setattr(engine, "Parakeet", lambda: rec)
    monkeypatch.setattr(
        diarize, "Pyannote", lambda: FakeDiarizer([SpeakerTurn(0, 2600, 0), SpeakerTurn(3400, 6000, 1)])
    )
    monkeypatch.setattr(models, "ensure", lambda m, on_fetch=None: Path("/nonexistent"))
    doc = await _ready(client, tones([(0.5, 2.5), (3.5, 5.5)], 6.0), "call.wav", "audio")
    assert doc["correctable"] and doc["corrected_at"] is None
    base = f"/api/documents/{doc['id']}/corrections"
    assert (await client.get(base)).json() == {"revision": 0, "edits": [], "speakers": {}, "updated_at": None}

    body = {"revision": 0, "edits": [{"start": 0, "end": 1, "text": "Parker"}], "speakers": {"1": " Anna "}}
    r = await client.post(base, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["revision"] == 1 and r.json()["speakers"] == {"1": "Anna"}
    assert (await client.post(base, json=body)).status_code == 409  # an editor on revision 0 is out of date

    after = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert after["corrected_at"] and after["ingested_at"] == doc["ingested_at"]  # correcting isn't re-ingesting
    async with get_sessionmaker()() as db:
        texts = list(await db.scalars(select(Block.content).where(Block.version_id == uuid.UUID(client.enqueued[-1]))))
    assert any(t.startswith("Speaker 1: Parker Scarves") for t in texts) and any(t.startswith("Anna: ") for t in texts)

    r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "Who paid the deposit?"})
    cite = next(d["citation"] for k, d in _sse(r.text) if k == "citation")
    assert cite["ref"].startswith("Anna, 0:0") and cite["location"]["regions"][0]["word_start"] >= 6

    calls: list[int] = []
    real = embeddings.get_embedder().embed_documents

    async def spy(texts: list[str]) -> list[list[float]]:
        calls.append(len(texts))
        return await real(texts)

    monkeypatch.setattr(embeddings.get_embedder(), "embed_documents", spy)
    r = await client.post(base, json={"revision": 1, "revert": [0]})  # undo: speaker 1's chunk text changes back
    assert r.json()["edits"] == [] and sum(calls) >= 1
    calls.clear()
    r = await client.post(base, json={"revision": 2, "edits": [{"start": 0, "end": 1, "text": "Harker"}]})
    assert r.json()["edits"] == [] and calls == []  # nothing changed: every chunk keeps its embedding
    r = await client.post(base, json={"revision": 3, "revert_all": True})
    assert r.json() == {**r.json(), "edits": [], "speakers": {}}
    assert (
        await client.post(base, json={"revision": 4, "edits": [{"start": 0, "end": 99, "text": "x"}]})
    ).status_code == 422
