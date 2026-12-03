"""Video -> IR blocks (ADR-0016): the soundtrack through the audio speech pipeline, and scenes (what was on screen) read
by OCR, or described by the vision model when they hold little text. Runs in the sandbox. Renditions: `video.mp4`
(a file: the copy the viewer plays), `transcript.json` (as audio's), `frames.json` (scenes), `frames.webp` (their
thumbnails, one sprite) and `poster.webp` (the first scene, shown before playback)."""

import gzip
import io
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from backend.core.config import get_settings
from backend.core.errors import InvalidFile
from backend.document_ir.models import (
    AudioRegion,
    ExtractLimits,
    ExtractResult,
    IRBlock,
    VideoFrame,
    VideoLocation,
    VisionTask,
)
from backend.extraction.formats.video import frames, playback
from backend.extraction.progress import report
from backend.moderation.samples import sample
from backend.ocr.blocks import page_blocks
from backend.ocr.engine import read_image
from backend.ocr.types import Box, OcrPage
from backend.transcription import media
from backend.transcription.blocks import paragraph_blocks
from backend.transcription.speech import Speech, recognise, transcript_json
from backend.transcription.types import Transcript

MAX_SCENES = 400  # scenes past this extend the last one (a 60-minute screen recording measured ~150)
THUMB_W = 256  # sprite cell width (height follows the picture's shape)
POSTER_SIDE = 1280
SPRITE_COLS = 10
TITLE_CHARS = 80
# A frame with fewer recognised chars than this is described by the vision model. Lower than images' 80: a title
# slide holds ~30 chars and needs no description; camera footage holds none, or a stray logo (spike D21).
DESCRIBE_BELOW = 20
# Rough share of the work per step (spike D21, 60 min on the M2): remux ~0, transcode 0.2 x real time, frames + OCR
# ~0.08, speech ~0.25.
REMUX_W, TRANSCODE_W, SCENES_W, SPEECH_W = 0.01, 0.2, 0.08, 0.25


@dataclass(slots=True)
class Scene:
    index: int  # 1-based, as VideoFrame.index and frames.json count
    start_ms: int
    text: str  # normalised on-screen words, to merge frames showing the same text
    title: str
    blocks: list[IRBlock]
    end_ms: int = 0


def extract_video(path: Path, limits: ExtractLimits) -> ExtractResult:
    if limits.out_dir is None:
        raise RuntimeError("video extraction needs ExtractLimits.out_dir for its playback copy")
    s = get_settings()
    max_ms = s.max_video_minutes * 60_000
    if limits.max_minutes is not None:
        max_ms = min(max_ms, limits.max_minutes * 60_000)
    info = media.ffprobe(path)
    video = media.first_stream(info, "video")
    if video is None or (video.get("disposition") or {}).get("attached_pic"):  # an MP4 of sound with cover art
        raise InvalidFile("no_video", "This file has no picture. Upload it with an audio extension, like .m4a.")
    audio = media.first_stream(info, "audio")
    duration = int(float(info.get("format", {}).get("duration") or video.get("duration") or 0) * 1000)
    if duration <= 0:
        raise InvalidFile("malformed_video", "This video couldn't be opened: its length is missing.")
    if duration > max_ms:
        raise media.too_long(max_ms)
    size = frames.display_size(video)

    mode = playback.how(video, audio)
    weights = [REMUX_W if mode == "remux" else TRANSCODE_W, SCENES_W, SPEECH_W if audio else 0.0]
    bands = _bands(weights)

    report(0.0, "Preparing playback")
    out = Path(limits.out_dir) / "video.mp4"
    playback.make(path, out, mode, size, duration, lambda f: report(_at(bands[0], f), "Preparing playback"))

    scenes, tasks, sprite, poster, pictures = _scenes(path, size, duration, bands[1])

    speech: Speech | None = None
    if audio is not None:
        info_a = media.probe(path, info)
        speech = recognise(path, info_a, max_ms, lambda f, label: report(_at(bands[2], f), label))
    spoken = paragraph_blocks(speech.transcript, speech.paragraphs, "vid:s", speech_location) if speech else []
    blocks = interleave(spoken, [b for sc in scenes for b in sc.blocks])
    if not blocks:
        raise InvalidFile("no_content", "No speech or on-screen text was found in this video.")
    if sum(len(b.content) for b in blocks) > limits.max_chars:
        raise InvalidFile("too_much_text", "This video holds more text than allowed.")

    t = speech.transcript if speech else Transcript(words=[], duration=duration, speakers=0, language=s.asr_language)
    renditions = {
        "transcript.json": transcript_json(t, speech.paragraphs if speech else [], speech.peaks if speech else []),
        "frames.json": _frames_json(scenes, duration, size, sprite),
    }
    if sprite is not None and poster is not None:
        renditions["frames.webp"] = _webp(sprite)
        renditions["poster.webp"] = _webp(poster)
    report(1.0, "Done")
    return ExtractResult(
        page_count=None,
        blocks=blocks,
        renditions=renditions,
        rendition_files={"video.mp4": str(out)},
        vision=tasks,
        pictures=pictures,
        metadata={
            "duration_ms": duration,
            "speakers": t.speakers,
            "scenes": len(scenes),
            "width": size[0],
            "height": size[1],
            "codec": video.get("codec_name"),
            "container": info.get("format", {}).get("format_name"),
            "playback": mode,
            "language": t.language,
            "asr": None
            if speech is None
            else {
                "engine": speech.engine,
                "diarization": speech.diarization,
                "words": len(t.words),
                "low_confidence_words": speech.low_words,
            },
        },
    )


def _scenes(
    path: Path, size: tuple[int, int], duration: int, band: tuple[float, float]
) -> tuple[list[Scene], list[VisionTask], Image.Image | None, Image.Image | None, list[bytes]]:
    """OCR each kept frame into a scene's blocks; frames showing the text of the scene before extend it. Only frames
    with little text go to the vision model (described whole); ink and figure regions inside frames are not read.
    Every kept frame is also sampled for screening."""
    w, h = size
    scenes: list[Scene] = []
    tasks: list[VisionTask] = []
    thumbs: list[Image.Image] = []
    pictures: list[bytes] = []
    section: list[str] = []
    poster: Image.Image | None = None
    th = max(2, round(THUMB_W * h / w))
    label = "Reading what's on screen"
    for t, img in frames.sample(path, size, duration, lambda f: report(_at(band, f), label)):
        if picture := sample(img):
            pictures.append(picture)
        if len(scenes) >= MAX_SCENES:
            continue  # no more scenes are read, but the rest of the video is still screened
        page = read_image(img)
        if page.blank:
            continue
        text = _normal(page)
        if text and scenes and text == scenes[-1].text:
            continue
        idx = len(scenes) + 1

        def to_rect(b: Box) -> list[float]:
            return [round(b[0] / w, 5), round(b[1] / h, 5), round(b[2] / w, 5), round(b[3] / h, 5)]

        def to_location(rects: list[list[float]], idx: int = idx, t: int = t) -> VideoLocation:
            return VideoLocation(frames=[VideoFrame(index=idx, start_ms=t, end_ms=t, rects=rects)])

        found, found_tasks, section = page_blocks(
            page,
            img,
            page_no=idx,
            prefix="vid:f",
            ordinal=0,
            to_rect=to_rect,
            to_location=to_location,
            section=section,
            describe_below=DESCRIBE_BELOW,
        )
        kept = [b for b in found if b.content or b.block_id.endswith(":pic")]
        for b in kept:
            b.page = None
            b.format_metadata["scene"] = {"index": idx, "start_ms": t, "end_ms": t}
        tasks += [k for k in found_tasks if k.block.block_id.endswith(":pic")]
        title = next((b.content for b in kept if b.content), "")[:TITLE_CHARS]
        scenes.append(Scene(idx, t, text, title, kept))
        thumbs.append(img.resize((THUMB_W, th), Image.Resampling.LANCZOS))
        if poster is None:
            poster = img.copy()
            poster.thumbnail((POSTER_SIDE, POSTER_SIDE))
    for i, sc in enumerate(scenes):
        _close(sc, scenes[i + 1].start_ms if i + 1 < len(scenes) else duration, tasks)
    return scenes, tasks, _sprite(thumbs) if thumbs else None, poster, pictures


def _close(scene: Scene, end_ms: int, tasks: list[VisionTask]) -> None:
    """A scene ends where the next begins: its blocks (and their vision placeholders) learn the end."""
    scene.end_ms = end_ms
    ids = {b.block_id for b in scene.blocks}
    for b in [*scene.blocks, *(k.block for k in tasks if k.block.block_id in ids)]:
        b.format_metadata["scene"]["end_ms"] = end_ms
        loc = b.source_location
        assert isinstance(loc, VideoLocation)
        loc.frames[0].end_ms = end_ms


def interleave(spoken: list[IRBlock], shown: list[IRBlock]) -> list[IRBlock]:
    """One reading order by time: a scene's blocks before the speech starting with it. Speech takes the section of
    the last heading on screen, so a question about a slide finds what was said over it."""

    def start(b: IRBlock) -> tuple[int, int]:
        scene = b.format_metadata.get("scene")
        return (scene["start_ms"], 0) if scene else (b.format_metadata["words"][0][2], 1)

    out: list[IRBlock] = []
    section: list[str] = []
    for i, b in enumerate(sorted([*shown, *spoken], key=start)):
        if "scene" in b.format_metadata:
            section = b.section_path
            out.append(b.model_copy(update={"ordinal": i}))
        else:
            out.append(b.model_copy(update={"ordinal": i, "section_path": list(section)}))
    return out


def speech_location(start: int, end: int, first: int, last: int) -> VideoLocation:
    return VideoLocation(regions=[AudioRegion(start_ms=start, end_ms=end, word_start=first, word_end=last)])


def _normal(page: OcrPage) -> str:
    words = " ".join(w.text for p in page.paragraphs for ln in p.lines for w in ln.words)
    return re.sub(r"[^\w]+", " ", words.lower()).strip()


def _bands(weights: list[float]) -> list[tuple[float, float]]:
    total, at, out = sum(weights) or 1.0, 0.0, []
    for w in weights:
        out.append((at, at + w / total))
        at += w / total
    return out


def _at(band: tuple[float, float], f: float) -> float:
    return band[0] + (band[1] - band[0]) * f


def _sprite(thumbs: list[Image.Image]) -> Image.Image:
    cols = min(SPRITE_COLS, len(thumbs))
    tw, th = thumbs[0].size
    sheet = Image.new("RGB", (cols * tw, math.ceil(len(thumbs) / cols) * th))
    for i, im in enumerate(thumbs):
        sheet.paste(im, ((i % cols) * tw, (i // cols) * th))
    return sheet


def _webp(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "WEBP", quality=72, method=4)
    return buf.getvalue()


def _frames_json(scenes: list[Scene], duration: int, size: tuple[int, int], sprite: Image.Image | None) -> bytes:
    """What the viewer needs for the scene strip: each scene's times and title; scene i is sprite cell i - 1."""
    th = max(2, round(THUMB_W * size[1] / size[0]))
    doc: dict[str, Any] = {
        "duration": duration,
        "width": size[0],
        "height": size[1],
        "thumb": [THUMB_W, th],
        "cols": min(SPRITE_COLS, len(scenes)) if sprite else 0,
        "scenes": [{"start": sc.start_ms, "end": sc.end_ms, "title": sc.title} for sc in scenes],
    }
    return gzip.compress(json.dumps(doc, separators=(",", ":")).encode(), mtime=0)
