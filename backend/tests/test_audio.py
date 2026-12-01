"""M11: audio format, transcription pipeline pieces, model fetching, diarization merge (ADR-0014). Engines are
faked (no model downloads); ffmpeg is real."""

import gzip
import hashlib
import io
import json
import shutil
import tarfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from backend.core.errors import InvalidFile, TransientError
from backend.document_ir.models import ExtractLimits
from backend.extraction.formats.audio import extractor
from backend.extraction.formats.audio.handler import AudioHandler
from backend.extraction.formats.audio.locate import label_audio, locate_audio
from backend.extraction.registry import budget, describe, detect
from backend.extraction.sandbox import run_sandboxed
from backend.grounding.validator import EvidenceBlock, validate_segment
from backend.tests.audiogen import FakeDiarizer, FakeRecogniser, convert, energy_spans, tones
from backend.transcription import diarize, engine, media, models, speech
from backend.transcription.blocks import paragraph_blocks, paragraphs
from backend.transcription.speech import clock
from backend.transcription.types import SpeakerTurn, Transcript, Word

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
LIMITS = ExtractLimits(max_pages=500, max_chars=2_000_000)
BURSTS = [(0.5, 2.5), (3.5, 5.0), (8.0, 10.0)]  # three speech stretches; a 3 s pause before the last


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Real decode and playback; scripted VAD, recogniser and diarizer; no model files."""
    rec = FakeRecogniser(["Welcome to the budget review.", "The total is 4,200 dollars.", "Thanks, I agree with that."])
    diar = FakeDiarizer([SpeakerTurn(400, 5100, 7), SpeakerTurn(7900, 10100, 3)])
    monkeypatch.setattr(engine, "speech_spans", energy_spans)
    monkeypatch.setattr(engine, "Parakeet", lambda: rec)
    monkeypatch.setattr(diarize, "Pyannote", lambda: diar)
    monkeypatch.setattr(models, "ensure", lambda m, on_fetch=None: Path("/nonexistent"))
    return {"rec": rec, "diar": diar}


def _write(tmp: Path, data: bytes, name: str) -> Path:
    p = tmp / name
    p.write_bytes(data)
    return p


# --- words, speakers, paragraphs -------------------------------------------------------------------------------


def test_tokens_become_words_with_times_and_confidence() -> None:
    toks = [" Hel", "lo", " world", "."]
    words = engine.tokens_to_words(
        toks, [0.0, 0.08, 0.4, 0.72], [0.08, 0.16, 0.32, 0.08], [-0.1, -0.1, -2.0, 0.0], 16000
    )
    assert [w.text for w in words] == ["Hello", "world."]
    assert (words[0].start, words[0].end) == (1000, 1240)  # offset 1 s; ends where its last piece ends
    assert (words[1].start, words[1].end) == (1400, 1800)
    assert words[0].conf == pytest.approx(0.905, abs=1e-3) and words[1].conf == pytest.approx(0.368, abs=1e-3)


def test_speech_stretches_get_context_without_overlapping() -> None:
    sr = 16_000
    spans = [(sr, 2 * sr), (2 * sr + 1600, 3 * sr), (int(9.95 * sr), 10 * sr)]  # 0.1 s gap, then near the end
    assert engine.pad(spans, 10 * sr) == [(12_800, 32_800), (32_800, 51_200), (156_000, 160_000)]


def test_word_never_ends_after_the_next_starts() -> None:
    words = engine.tokens_to_words([" a", " b"], [0.0, 0.1], [0.5, 0.1], [0.0, 0.0], 0)
    assert words[0].end == 100


def test_speakers_go_to_words_by_overlap_then_nearest_and_are_renumbered() -> None:
    words = [Word("a", 0, 400, 1), Word("b", 500, 900, 1), Word("c", 2000, 2300, 1), Word("d", 5000, 5200, 1)]
    turns = [SpeakerTurn(0, 450, 9), SpeakerTurn(450, 1000, 4), SpeakerTurn(2100, 3000, 9)]
    assert diarize.assign(words, turns) == 2
    # c overlaps the second turn of speaker 9; d is past every turn: the nearest one (speaker 9 again).
    assert [w.speaker for w in words] == [0, 1, 0, 0]


def _unit(*xs: float) -> "np.ndarray":
    v = np.array(xs, dtype=np.float32)
    return v / np.linalg.norm(v)


def test_voices_split_by_clustering_are_merged_and_stray_turns_reassigned() -> None:
    a, a2, b, c = _unit(1, 0, 0), _unit(0.95, 0.31, 0), _unit(0.4, 0.92, 0), _unit(0, 0, 1)  # a~a2 0.95, a~b 0.4
    voice = {0: a, 10_000: a2, 20_000: b, 30_000: b, 40_000: b, 50_000: a, 60_000: c}
    turns = [
        SpeakerTurn(0, 9000, 0),  # voice a
        SpeakerTurn(10_000, 19_000, 3),  # voice a, split off into its own cluster: merged back
        SpeakerTurn(20_000, 29_000, 1),  # voice b
        SpeakerTurn(30_000, 39_000, 1),
        SpeakerTurn(40_000, 49_000, 1),
        SpeakerTurn(50_000, 59_000, 1),  # voice a inside b's cluster: re-assigned by its own embedding
        SpeakerTurn(60_000, 60_800, 5),  # 0.8 s, its own cluster, too short to embed: takes its neighbour's voice
    ]
    out = diarize.merge_voices(turns, lambda s, e: voice[s])
    assert [t.speaker for t in out] == [0, 0, 1, 1, 1, 0, 0]
    assert [(t.start, t.end) for t in out] == [(t.start, t.end) for t in turns]


def test_a_cluster_with_little_speech_joins_the_nearest_voice() -> None:
    a, b, stray = _unit(1, 0), _unit(0, 1), _unit(0.6, 0.8)  # stray is nearer b (0.8) than a (0.6)
    turns = [SpeakerTurn(0, 60_000, 0), SpeakerTurn(60_000, 120_000, 1), SpeakerTurn(120_000, 121_600, 2)]
    vec = {0: a, 60_000: b, 120_000: stray}  # the third cluster holds 1.3% of the speech: folded, not a speaker
    out = diarize.merge_voices(turns, lambda s, e: vec[s])
    assert [t.speaker for t in out] == [0, 1, 1]


def test_a_voice_heard_in_one_short_turn_joins_the_nearest_voice() -> None:
    a, b, lone = _unit(1, 0, 0), _unit(0, 1, 0), _unit(0.65, 0, 0.76)  # owner call: one 3.5 s turn, 0.65 like a
    turns = [SpeakerTurn(i * 5000, i * 5000 + 4000, i % 2) for i in range(10)] + [SpeakerTurn(50_000, 53_500, 2)]
    vec = {t.start: (a, b)[t.speaker] for t in turns[:10]} | {50_000: lone}
    out = diarize.merge_voices(turns, lambda s, e: vec[s])
    assert {t.speaker for t in out} == {0, 1} and out[-1].speaker == 0  # 8.8% of speech, still not a speaker
    long = [*turns[:10], SpeakerTurn(50_000, 62_000, 2)]  # one 12 s turn is enough to stand alone
    assert diarize.merge_voices(long, lambda s, e: vec[s])[-1].speaker == 2


def test_merge_without_any_embeddable_turn_changes_nothing() -> None:
    turns = [SpeakerTurn(0, 500, 0), SpeakerTurn(600, 900, 1)]
    assert diarize.merge_voices(turns, lambda s, e: _unit(1, 0)) == turns


def test_no_turns_means_one_speaker() -> None:
    words = [Word("a", 0, 100, 1)]
    assert diarize.assign(words, []) == 1 and words[0].speaker == 0


def test_paragraphs_split_on_speaker_pause_and_length() -> None:
    w = [Word("One.", 0, 300, 1), Word("Two.", 400, 700, 1, speaker=1), Word("Three.", 3000, 3300, 1, speaker=1)]
    assert [len(p.words) for p in paragraphs(w)] == [1, 1, 1]  # a speaker change, then a 2.3 s pause
    long = [Word(f"w{i}" + ("." if i == 64 else ""), i * 300, i * 300 + 250, 1) for i in range(130)]
    sizes = [len(p.words) for p in paragraphs(long)]
    assert sizes[0] == 65  # past 60 words, the paragraph ends at the next sentence end
    assert max(sizes) <= 120  # and never grows past 120 words


def test_blocks_carry_speaker_prefix_word_spans_and_locations() -> None:
    words = [Word("Hi", 0, 200, 0.9), Word("there.", 250, 500, 0.5), Word("Yes.", 900, 1100, 1.0, speaker=1)]
    t = Transcript(words, 1200, speakers=2)
    blocks = paragraph_blocks(t, paragraphs(words), "aud", extractor.audio_location)
    assert [b.content for b in blocks] == ["Speaker 1: Hi there.", "Speaker 2: Yes."]
    b = blocks[0]
    assert b.format_metadata["words"] == [[11, 13, 0, 200, 0, 1], [14, 20, 250, 500, 1, 2]]
    assert b.format_metadata["first"] == 0
    assert b.content[11:13] == "Hi" and b.confidence == 0.7 and b.page is None
    assert blocks[1].format_metadata == {"words": [[11, 15, 900, 1100, 2, 3]], "first": 2, "speaker": "Speaker 2"}
    one = paragraph_blocks(Transcript(words[:2], 600), paragraphs(words[:2]), "aud", extractor.audio_location)
    assert one[0].content == "Hi there." and "speaker" not in one[0].format_metadata  # one voice: no label


def test_locate_maps_a_quote_to_times_and_word_indices() -> None:
    meta = {"words": [[11, 13, 0, 200], [14, 20, 250, 500], [21, 24, 600, 900]], "first": 40, "speaker": "Speaker 1"}
    content = "Speaker 1: Hi there. Bye"
    loc = locate_audio(content, None, meta, content.index("there"), len(content))
    r = loc.regions[0]
    assert (r.start_ms, r.end_ms, r.word_start, r.word_end) == (250, 900, 41, 43) and loc.speaker == "Speaker 1"
    assert label_audio(loc.model_dump()) == "Speaker 1, 0:00"  # under a second: one time, not a range
    assert label_audio({"regions": [{"start_ms": 61_000, "end_ms": 3_725_000}], "speaker": None}) == "1:01–1:02:05"
    assert clock(3_599_999) == "59:59" and clock(3_600_000) == "1:00:00"


def test_fabricated_quote_is_rejected_and_low_confidence_flagged() -> None:
    words = [Word("Revenue", 0, 300, 0.4), Word("grew.", 350, 600, 0.5)]
    (b,) = paragraph_blocks(Transcript(words, 700), paragraphs(words), "aud", extractor.audio_location)
    ev = EvidenceBlock(b.block_id, "audio", b.content, b.page, b.format_metadata, b.confidence)
    v = validate_segment("Revenue grew.", [{"block_id": "b0", "quote": "Revenue grew"}], {"b0": ev}, 90)
    assert v.ok and v.citations[0].flags == ["low_confidence"] and v.citations[0].ref == "0:00"
    bad = validate_segment("Revenue fell.", [{"block_id": "b0", "quote": "Revenue fell sharply"}], {"b0": ev}, 90)
    assert not bad.ok and bad.rejected[0]["reason"] == "quote_not_found"


# --- detection --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("ext", ["mp3", "m4a", "flac", "ogg", "opus", "webm"])
def test_every_accepted_container_is_detected(tmp_path: Path, ext: str) -> None:
    data = convert(tones(BURSTS[:1], 3.0), tmp_path, ext)
    assert detect(f"talk.{ext}", data[:64]).name == "audio"


def test_detection_rejects_mismatched_content() -> None:
    assert detect("a.wav", tones([], 0.1)[:64]).name == "audio"
    with pytest.raises(InvalidFile) as e:
        detect("talk.mp3", b"%PDF-1.7\n")
    assert e.value.code == "type_mismatch"


def test_audio_gets_its_own_sandbox_budget() -> None:
    timeout, mem = budget(AudioHandler())
    assert timeout == 7200 and mem >= 3072


def test_extent_is_duration_and_voices() -> None:
    h = AudioHandler()
    assert h.extent(None, {"duration_ms": 125_000, "speakers": 3}) == "2:05, 3 speakers"
    assert h.extent(None, {"duration_ms": 3_725_000, "speakers": 1}) == "1:02:05"
    assert h.extent(None, {}) is None


# --- media ------------------------------------------------------------------------------------------------------


def test_decode_resamples_to_16k_mono(tmp_path: Path) -> None:
    p = _write(tmp_path, tones(BURSTS[:1], 3.0, sr=44_100), "a.wav")
    info = media.probe(p)
    assert info.duration_ms == 3000 and info.sample_rate == 44_100 and info.codec == "pcm_s16le"
    audio = media.decode(p, info.duration_ms, 60_000)
    assert audio.dtype.name == "float32" and abs(len(audio) - 3 * media.SR) < 200
    assert len(media.peaks(audio)) == 30 and max(media.peaks(audio)) == 100


def test_decode_stops_at_the_limit_even_if_the_header_lies(tmp_path: Path) -> None:
    p = _write(tmp_path, tones([], 90.0), "long.wav")
    with pytest.raises(InvalidFile) as e:
        media.decode(p, 1000, 60_000)  # header "says" 1 s; the real 90 s passes the 1-minute limit
    assert e.value.code == "too_long"


def test_damaged_and_silent_files_fail_gracefully(tmp_path: Path, fakes: dict[str, Any]) -> None:
    junk = _write(tmp_path, b"ID3" + b"\x00" * 500, "junk.mp3")
    with pytest.raises(InvalidFile) as e:
        extractor.extract_audio(junk, LIMITS)
    assert e.value.code in {"malformed_audio", "no_audio"}
    silent = _write(tmp_path, tones([], 5.0), "silence.wav")
    with pytest.raises(InvalidFile) as e:
        extractor.extract_audio(silent, LIMITS)
    assert e.value.code == "no_speech"


def test_too_long_is_refused_before_decoding(tmp_path: Path, fakes: dict[str, Any], monkeypatch: Any) -> None:
    from backend.core.config import get_settings

    monkeypatch.setattr(get_settings(), "max_audio_minutes", 1)
    with pytest.raises(InvalidFile) as e:
        extractor.extract_audio(_write(tmp_path, tones([], 61.0), "a.wav"), LIMITS)
    assert e.value.code == "too_long" and "1-minute" in e.value.message


# --- the extractor end to end (fake engines) ---------------------------------------------------------------------


def test_extract_builds_speaker_paragraphs_renditions_and_metadata(tmp_path: Path, fakes: dict[str, Any]) -> None:
    src = _write(tmp_path, convert(tones(BURSTS, 11.0), tmp_path, "mp3"), "meeting.mp3")
    r = extractor.extract_audio(src, LIMITS)
    assert [b.content for b in r.blocks] == [
        "Speaker 1: Welcome to the budget review. The total is 4,200 dollars.",
        "Speaker 2: Thanks, I agree with that.",
    ]
    assert r.page_count is None and r.metadata["speakers"] == 2 and r.metadata["codec"] == "mp3"
    assert r.metadata["asr"] == {
        "engine": "fake-asr",
        "diarization": diarize.ENGINE,
        "words": 15,
        "low_confidence_words": 0,
    }
    assert 10_900 <= r.metadata["duration_ms"] <= 11_200
    loc = r.blocks[1].source_location
    assert loc.kind == "audio" and loc.regions[0].word_start == 10 and loc.regions[0].start_ms >= 7900
    t = json.loads(gzip.decompress(r.renditions["transcript.json"]))
    assert [p["speaker"] for p in t["paragraphs"]] == [0, 1] and t["low"] == speech.LOW_WORD
    assert sum(len(p["words"]) for p in t["paragraphs"]) == 15 and len(t["peaks"]) == 110
    m4a = r.renditions["audio.m4a"]
    assert m4a[4:8] == b"ftyp"
    play = _write(tmp_path, m4a, "play.m4a")
    assert media.probe(play).codec == "aac" and abs(media.probe(play).duration_ms - 11_000) < 150


def test_one_voice_has_no_speaker_labels(tmp_path: Path, fakes: dict[str, Any], monkeypatch: Any) -> None:
    from backend.core.config import get_settings

    monkeypatch.setattr(get_settings(), "diarization_enabled", False)
    r = extractor.extract_audio(_write(tmp_path, tones(BURSTS, 11.0), "a.wav"), LIMITS)
    assert r.blocks[0].content.startswith("Welcome") and r.metadata["speakers"] == 1
    assert (
        r.metadata["asr"]["diarization"] is None and describe(r.blocks[0].source_location.model_dump()) == "0:00–0:04"
    )


def test_transcript_holding_too_much_text_is_refused(tmp_path: Path, fakes: dict[str, Any]) -> None:
    with pytest.raises(InvalidFile) as e:
        extractor.extract_audio(
            _write(tmp_path, tones(BURSTS, 11.0), "a.wav"), ExtractLimits(max_pages=1, max_chars=10)
        )
    assert e.value.code == "too_much_text"


# --- model fetching ---------------------------------------------------------------------------------------------


def _model(tmp: Path, files: dict[str, bytes], digests: dict[str, str] | None = None) -> models.Model:
    arc = tmp / "m.tar.bz2"
    with tarfile.open(arc, "w:bz2") as tar:
        for name, data in {**files, "README.md": b"not wanted"}.items():
            info = tarfile.TarInfo(f"pkg/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    sums = digests or {n: hashlib.sha256(d).hexdigest() for n, d in files.items()}
    return models.Model("test-model", arc.as_uri(), sums, 1)


def test_ensure_fetches_listed_files_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    monkeypatch.setattr(get_settings(), "asr_model_dir", str(tmp_path / "models"))
    m = _model(tmp_path, {"a.onnx": b"weights", "tokens.txt": b"x y"})
    fetched: list[str] = []
    folder = models.ensure(m, lambda mm: fetched.append(mm.name))
    assert sorted(p.name for p in folder.iterdir()) == ["a.onnx", "tokens.txt"]  # README not extracted
    assert models.ensure(m, lambda mm: fetched.append(mm.name)) == folder and fetched == ["test-model"]


def test_ensure_refuses_a_bad_checksum_and_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    monkeypatch.setattr(get_settings(), "asr_model_dir", str(tmp_path / "models"))
    m = _model(tmp_path, {"a.onnx": b"tampered"}, {"a.onnx": "0" * 64})
    with pytest.raises(models.ModelUnavailable):
        models.ensure(m)
    assert not (tmp_path / "models" / "test-model" / "a.onnx").exists()
    assert isinstance(models.ModelUnavailable("x"), TransientError)  # the job is retried, the file isn't blamed


def _unavailable() -> None:
    raise models.ModelUnavailable("parakeet: download failed (URLError)")


def test_sandbox_passes_a_model_outage_through_as_transient() -> None:
    with pytest.raises(TransientError) as e:
        run_sandboxed(_unavailable, timeout_s=30, mem_mb=512)
    assert not isinstance(e.value, InvalidFile) and "download failed" in str(e.value)
