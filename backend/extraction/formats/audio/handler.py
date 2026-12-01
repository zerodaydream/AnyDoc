"""Audio format handler: detection by container signature, extent as duration and voices (ADR-0014)."""

from pathlib import Path
from typing import Any

from backend.document_ir.models import ExtractLimits, ExtractResult, IRBlock
from backend.extraction.formats.audio.corrections import correct
from backend.extraction.formats.audio.extractor import extract_audio
from backend.transcription.speech import clock


class AudioHandler:
    name: str = "audio"
    label: str = "Audio"
    extensions: tuple[str, ...] = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".webm")
    # The viewer plays the AAC rendition; the original is offered as a download, never played from the upload.
    media_type: str = "application/octet-stream"
    uses_asr: bool = True
    correctable: str = "transcript.json"  # the rendition owner corrections apply to (backend/corrections)

    def sniff(self, head: bytes) -> bool:
        return (
            head.startswith((b"ID3", b"fLaC", b"OggS", b"\x1a\x45\xdf\xa3"))  # MP3 tag, FLAC, Ogg/Opus, WebM
            or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)  # MPEG audio frame
            or (head[:4] == b"RIFF" and head[8:12] == b"WAVE")
            or head[4:8] == b"ftyp"  # MP4 family (M4A); ffprobe confirms an audio stream
        )

    def extract(self, path: Path, limits: ExtractLimits) -> ExtractResult:
        return extract_audio(path, limits)

    def correct(
        self, source: bytes, edits: list[dict[str, Any]], names: dict[int, str], current: list[IRBlock]
    ) -> tuple[list[dict[str, Any]], list[IRBlock]]:
        """The rebuilt transcript blocks replace all of `current` (an audio file holds nothing else)."""
        return correct(source, edits, names)

    def extent(self, page_count: int | None, meta: dict[str, Any]) -> str | None:
        ms = meta.get("duration_ms")
        if not isinstance(ms, int):
            return None
        n = meta.get("speakers", 1)
        return clock(ms) + (f", {n} speakers" if isinstance(n, int) and n > 1 else "")
