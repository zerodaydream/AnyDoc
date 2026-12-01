"""M12: video format — detection, playback copy, scene sampling, extraction with OCR + speech, locations, corrections
(ADR-0016). Speech engines are faked as in test_audio; ffmpeg and OCR are real."""

import gzip
import io
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from backend.core.config import get_settings
from backend.core.errors import InvalidFile
from backend.document_ir.models import ExtractLimits, VideoLocation
from backend.extraction.formats.audio.corrections import correct
from backend.extraction.formats.video import frames, playback
from backend.extraction.formats.video.extractor import extract_video
from backend.extraction.formats.video.handler import VideoHandler
from backend.extraction.formats.video.locate import label_video, locate_video
from backend.extraction.registry import budget, describe, detect, upload_limit_mb
from backend.tests.audiogen import FakeDiarizer, FakeRecogniser, convert, energy_spans, tones
from backend.tests.ocrgen import FONT
from backend.tests.videogen import picture, slide, video
from backend.transcription import diarize, engine, media, models
from backend.transcription.types import SpeakerTurn

pytestmark = [
    pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg"),
    pytest.mark.skipif(not Path(FONT).is_file(), reason="needs the test font"),
]
BURSTS = [(0.5, 3.0), (4.5, 7.0)]  # speech under each slide


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> FakeRecogniser:
    rec = FakeRecogniser(["Revenue grew this quarter.", "Next we approve the Hull budget."])
    monkeypatch.setattr(engine, "speech_spans", energy_spans)
    monkeypatch.setattr(engine, "Parakeet", lambda: rec)
    monkeypatch.setattr(
        diarize, "Pyannote", lambda: FakeDiarizer([SpeakerTurn(0, 3500, 0), SpeakerTurn(4000, 8000, 1)])
    )
    monkeypatch.setattr(models, "ensure", lambda m, on_fetch=None: Path("/nonexistent"))
    return rec


def _limits(tmp: Path) -> ExtractLimits:
    out = tmp / "out"
    out.mkdir(exist_ok=True)
    return ExtractLimits(max_pages=500, max_chars=2_000_000, out_dir=str(out))


def _slides() -> list[tuple[Any, float]]:
    return [
        (slide("Revenue", ["Q3 revenue: 4.2 million", "Up 18% on Q2"]), 4.0),
        (slide("Next steps", ["Approve the Hull budget", "Vote on 30 November"]), 4.0),
    ]


def _write(tmp: Path, data: bytes, name: str) -> Path:
    p = tmp / name
    p.write_bytes(data)
    return p


# --- detection and limits ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "codec"),
    [
        ("v.mp4", None),
        ("v.mov", None),
        ("v.m4v", None),
        ("v.mkv", None),
        ("v.webm", ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8"]),
    ],
)
def test_every_accepted_container_is_detected_as_video(tmp_path: Path, name: str, codec: list[str] | None) -> None:
    data = video(tmp_path, [(slide("A", ["b"]), 1.0)], name=name, codec=codec)
    assert detect(name, data[:1024]).name == "video"


def test_webm_of_sound_alone_is_audio_and_garbage_is_refused(tmp_path: Path) -> None:
    assert detect("note.webm", convert(tones([(0.2, 1.0)], 1.5), tmp_path, "webm")[:1024]).name == "audio"
    with pytest.raises(InvalidFile) as e:
        detect("clip.mp4", b"%PDF-1.7\n" + b"\0" * 64)
    assert e.value.code == "type_mismatch" and "Video" in e.value.message


def test_video_gets_the_speech_budget_and_its_own_upload_cap() -> None:
    h = detect("a.mp4", b"\0\0\0\x18ftypisom")
    assert budget(h) == (
        get_settings().asr_timeout_s,
        max(get_settings().parse_memory_mb, get_settings().asr_memory_mb),
    )
    assert upload_limit_mb(h) == 500 and upload_limit_mb(detect("a.pdf", b"%PDF-1.7")) == 100


def test_extent_is_duration_and_voices() -> None:
    assert VideoHandler().extent(None, {"duration_ms": 754_000, "speakers": 2}) == "12:34, 2 speakers"
    assert VideoHandler().extent(None, {"duration_ms": 61_000, "speakers": 0}) == "1:01"


# --- playback copy and frame geometry ----------------------------------------------------------------------------


def test_playback_remuxes_browser_codecs_and_transcodes_the_rest() -> None:
    h264 = {"codec_name": "h264", "pix_fmt": "yuv420p"}
    assert playback.how(h264, {"codec_name": "aac"}) == "remux"
    assert playback.how(h264, None) == "remux"
    assert playback.how(h264, {"codec_name": "opus"}) == "audio"
    assert playback.how({"codec_name": "h264", "pix_fmt": "yuv420p10le"}, None) == "transcode"
    assert playback.how({"codec_name": "hevc", "pix_fmt": "yuv420p"}, None) == "transcode"
    assert playback.target((1920, 1080)) == (1280, 720) and playback.target((1080, 1920)) == (720, 1280)
    assert playback.target((640, 360)) == (640, 360)


def test_display_size_turns_phone_video_upright_and_caps_it() -> None:
    portrait = {"width": 3840, "height": 2160, "side_data_list": [{"rotation": -90}]}
    assert frames.display_size(portrait) == (1080, 1920)
    assert frames.display_size({"width": 1280, "height": 720, "tags": {"rotate": "180"}}) == (1280, 720)
    assert frames.display_size({"width": 720, "height": 576, "sample_aspect_ratio": "64:45"}) == (1024, 576)
    with pytest.raises(InvalidFile):
        frames.display_size({"width": 0, "height": 0})


def test_scenes_are_kept_when_the_picture_changes_and_holds_still(tmp_path: Path) -> None:
    data = video(tmp_path, [*_slides(), (picture(), 3.0)])
    kept = [t for t, _ in frames.sample(_write(tmp_path, data, "v.mp4"), (640, 360), 11_000, lambda f: None)]
    assert len(kept) == 3 and kept[0] == 0
    assert abs(kept[1] - 4000) <= 1000 and abs(kept[2] - 8000) <= 1000


# --- extraction end to end ---------------------------------------------------------------------------------------


def test_extract_interleaves_scenes_and_speech_with_renditions(tmp_path: Path, fakes: FakeRecogniser) -> None:
    src = _write(tmp_path, video(tmp_path, _slides(), sound=tones(BURSTS, 8.0)), "review.mp4")
    r = extract_video(src, _limits(tmp_path))

    kinds = ["scene" if "scene" in b.format_metadata else "speech" for b in r.blocks]
    assert kinds[0] == "scene" and "speech" in kinds and [b.ordinal for b in r.blocks] == list(range(len(r.blocks)))
    shown = [b for b in r.blocks if "scene" in b.format_metadata]
    assert shown[0].content == "Revenue" and shown[0].type == "heading" and shown[0].page is None
    assert any("4.2 million" in b.content for b in shown)
    first = shown[0].source_location
    assert isinstance(first, VideoLocation) and first.frames[0].index == 1 and first.frames[0].start_ms == 0
    assert 3000 <= first.frames[0].end_ms <= 5000  # closed where the next slide begins
    spoken = [b for b in r.blocks if "scene" not in b.format_metadata]
    assert spoken[0].content == "Speaker 1: Revenue grew this quarter." and spoken[0].section_path == ["Revenue"]
    assert spoken[1].section_path == ["Next steps"]  # said over the second slide
    loc = spoken[1].source_location
    assert isinstance(loc, VideoLocation) and loc.regions[0].start_ms >= 4000 and not loc.frames

    assert r.vision == []  # slides are read, never described (vision costs a call)
    assert r.metadata["playback"] == "remux" and r.metadata["scenes"] == 2 and r.metadata["speakers"] == 2
    assert (r.metadata["width"], r.metadata["height"]) == (1280, 720) and r.metadata["asr"]["words"] == 10
    fr = json.loads(gzip.decompress(r.renditions["frames.json"]))
    assert [s["title"] for s in fr["scenes"]] == ["Revenue", "Next steps"] and fr["thumb"] == [256, 144]
    assert fr["scenes"][1]["end"] == r.metadata["duration_ms"] and fr["cols"] == 2
    assert r.renditions["frames.webp"][8:12] == b"WEBP"
    assert Image.open(io.BytesIO(r.renditions["poster.webp"])).size == (1280, 720)
    t = json.loads(gzip.decompress(r.renditions["transcript.json"]))
    assert len(t["paragraphs"]) == 2 and t["peaks"]
    play = Path(r.rendition_files["video.mp4"])
    assert play.parent == tmp_path / "out"
    info = media.ffprobe(play)
    assert [s["codec_name"] for s in info["streams"]] == ["h264", "aac"]
    assert play.read_bytes()[:64].find(b"moov") > 0  # index first: the browser can seek before it has it all


def test_vp9_webm_is_transcoded_to_h264(tmp_path: Path, fakes: FakeRecogniser) -> None:
    vp9 = ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-c:a", "libopus"]
    src = _write(tmp_path, video(tmp_path, _slides(), tones(BURSTS, 8.0), "v.webm", vp9), "v.webm")
    r = extract_video(src, _limits(tmp_path))
    assert r.metadata["playback"] == "transcode" and r.metadata["codec"] == "vp9"
    streams = media.ffprobe(Path(r.rendition_files["video.mp4"]))["streams"]
    assert [(s["codec_name"], s.get("height")) for s in streams] == [("h264", 720), ("aac", None)]


def test_silent_video_is_read_from_its_frames(tmp_path: Path) -> None:
    r = extract_video(_write(tmp_path, video(tmp_path, _slides()), "v.mp4"), _limits(tmp_path))
    assert r.metadata["asr"] is None and r.metadata["speakers"] == 0
    assert all("scene" in b.format_metadata for b in r.blocks) and r.blocks
    assert json.loads(gzip.decompress(r.renditions["transcript.json"]))["paragraphs"] == []


def test_a_picture_without_text_goes_to_the_vision_model(tmp_path: Path) -> None:
    r = extract_video(_write(tmp_path, video(tmp_path, [(picture(), 3.0)]), "v.mp4"), _limits(tmp_path))
    assert len(r.vision) == 1 and r.vision[0].task == "describe" and r.vision[0].block.block_id.endswith(":pic")
    loc = r.vision[0].block.source_location
    assert isinstance(loc, VideoLocation) and loc.frames[0].end_ms == r.metadata["duration_ms"]
    assert [b.block_id for b in r.blocks] == [r.vision[0].block.block_id]  # the placeholder the vision step fills


def test_files_that_are_not_usable_video_fail_gracefully(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    limits = _limits(tmp_path)
    sound = _write(tmp_path, convert(tones([(0.2, 1.0)], 1.5), tmp_path, "m4a"), "sound.mp4")
    with pytest.raises(InvalidFile) as e:
        extract_video(sound, limits)
    assert e.value.code == "no_video"
    blank = video(tmp_path, [(slide("", []), 2.0)])  # a white frame, no sound
    with pytest.raises(InvalidFile) as e:
        extract_video(_write(tmp_path, blank, "blank.mp4"), limits)
    assert e.value.code == "no_content"
    with pytest.raises(InvalidFile) as e:
        extract_video(_write(tmp_path, b"\0\0\0\x18ftypisom" + b"\0" * 500, "bad.mp4"), limits)
    assert e.value.code == "malformed_audio"
    monkeypatch.setattr(get_settings(), "max_video_minutes", 0)
    with pytest.raises(InvalidFile) as e:
        extract_video(_write(tmp_path, video(tmp_path, _slides()), "long.mp4"), limits)
    assert e.value.code == "too_long"


# --- locations and corrections -----------------------------------------------------------------------------------


def test_locate_maps_on_screen_text_to_its_scene_and_speech_to_times(tmp_path: Path, fakes: FakeRecogniser) -> None:
    r = extract_video(_write(tmp_path, video(tmp_path, _slides(), tones(BURSTS, 8.0)), "v.mp4"), _limits(tmp_path))
    shown = next(b for b in r.blocks if "4.2 million" in b.content)
    i = shown.content.index("4.2 million")
    loc = locate_video(shown.content, shown.page, shown.format_metadata, i, i + 11)
    assert loc.frames[0].index == 1 and len(loc.frames[0].rects) == 1 and not loc.regions
    x0, y0, x1, y1 = loc.frames[0].rects[0]
    assert 0 < x0 < x1 < 1 and 0 < y0 < y1 < 1
    assert describe(loc.model_dump()) == "on screen at 0:00"
    spoken = next(b for b in r.blocks if "Hull" in b.content and "scene" not in b.format_metadata)
    j = spoken.content.index("Hull")
    sloc = locate_video(spoken.content, None, spoken.format_metadata, j, j + 4)
    assert sloc.regions[0].start_ms >= 4000 and sloc.speaker == "Speaker 2" and not sloc.frames
    assert label_video(sloc.model_dump()).startswith("Speaker 2, 0:0")


def test_corrections_rebuild_speech_and_keep_the_scenes(tmp_path: Path, fakes: FakeRecogniser) -> None:
    r = extract_video(_write(tmp_path, video(tmp_path, _slides(), tones(BURSTS, 8.0)), "v.mp4"), _limits(tmp_path))
    source = r.renditions["transcript.json"]
    kept, blocks = VideoHandler().correct(source, [{"start": 8, "end": 9, "text": "Hall"}], {1: "Anna"}, r.blocks)
    assert kept == [{"start": 8, "end": 9, "text": "Hall"}]
    assert [b.content for b in blocks if "scene" in b.format_metadata] == [
        b.content for b in r.blocks if "scene" in b.format_metadata
    ]
    spoken = [b for b in blocks if "scene" not in b.format_metadata]
    assert spoken[1].content == "Anna: Next we approve the Hall budget." and spoken[1].section_path == ["Next steps"]
    assert spoken[1].block_id.startswith("vid:s:") and [b.ordinal for b in blocks] == list(range(len(blocks)))
    assert correct(source, [], {}, "vid:s")[1][0].block_id.startswith("vid:s:")
