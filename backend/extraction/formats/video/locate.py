"""Map a verified char span of a video block to its source: speech to times and transcript words (as audio), on-screen
text to its scene and normalised boxes (as an image)."""

from typing import Any

from backend.document_ir.models import VideoFrame, VideoLocation
from backend.extraction.formats.audio.locate import label_audio, locate_audio
from backend.extraction.formats.image.locate import locate_image
from backend.transcription.speech import clock


def locate_video(
    content: str, page: int | None, format_metadata: dict[str, Any], start: int, end: int
) -> VideoLocation:
    scene = format_metadata.get("scene")
    if scene is None:
        a = locate_audio(content, page, format_metadata, start, end)
        return VideoLocation(regions=a.regions, speaker=a.speaker, char_start=start, char_end=end)
    rects = locate_image(content, 1, format_metadata, start, end).regions[0].rects
    frame = VideoFrame(index=scene["index"], start_ms=scene["start_ms"], end_ms=scene["end_ms"], rects=rects)
    return VideoLocation(frames=[frame], char_start=start, char_end=end)


def label_video(location: dict[str, Any]) -> str:
    """In words: "Speaker 2, 12:04–12:31" for speech, "on screen at 12:04" for what was shown."""
    if location.get("frames"):
        return f"on screen at {clock(location['frames'][0]['start_ms'])}"
    return label_audio(location)
