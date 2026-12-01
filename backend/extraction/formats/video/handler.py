"""Video format handler: detection by container signature, extent as duration and voices, corrections over the
transcript that keep the on-screen text blocks (ADR-0016)."""

from pathlib import Path
from typing import Any

from backend.core.config import get_settings
from backend.document_ir.models import ExtractLimits, ExtractResult, IRBlock
from backend.extraction.formats.audio.corrections import correct
from backend.extraction.formats.video.extractor import extract_video, interleave, speech_location
from backend.transcription.speech import clock

_EBML = b"\x1a\x45\xdf\xa3"
_ISO_BOXES = (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip")  # first box of MP4 / QuickTime files
_VIDEO_TRACK = b"\x83\x81\x01"  # Matroska TrackType = 1 (video), written in the Tracks header near the start


class VideoHandler:
    name: str = "video"
    label: str = "Video"
    extensions: tuple[str, ...] = (".mp4", ".mov", ".m4v", ".webm", ".mkv")
    # The viewer plays the MP4 rendition; the original is offered as a download, never played from the upload.
    media_type: str = "application/octet-stream"
    uses_asr: bool = True
    correctable: str = "transcript.json"

    def upload_limit_mb(self) -> int:
        return get_settings().max_video_mb

    def sniff(self, head: bytes) -> bool:
        """MP4/QuickTime by box type; Matroska/WebM only with a video track in its header, so a WebM of sound alone
        falls through to audio (both share .webm)."""
        if head[4:8] in _ISO_BOXES:
            return True
        return head.startswith(_EBML) and (_VIDEO_TRACK in head or b"matroska" in head[:64])

    def extract(self, path: Path, limits: ExtractLimits) -> ExtractResult:
        return extract_video(path, limits)

    def correct(
        self, source: bytes, edits: list[dict[str, Any]], names: dict[int, str], current: list[IRBlock]
    ) -> tuple[list[dict[str, Any]], list[IRBlock]]:
        """Rebuilt transcript blocks, put back in time order among the unchanged scene blocks."""
        kept, spoken = correct(source, edits, names, "vid:s", speech_location)
        return kept, interleave(spoken, [b for b in current if "scene" in b.format_metadata])

    def extent(self, page_count: int | None, meta: dict[str, Any]) -> str | None:
        ms = meta.get("duration_ms")
        if not isinstance(ms, int):
            return None
        n = meta.get("speakers", 1)
        return clock(ms) + (f", {n} speakers" if isinstance(n, int) and n > 1 else "")
