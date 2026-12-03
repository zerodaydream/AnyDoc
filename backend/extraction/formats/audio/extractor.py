"""Recording -> transcript IR blocks via local speech recognition and speaker diarization (ADR-0014). Runs in the
sandbox. Renditions: `audio.m4a` (what the viewer plays) and `transcript.json` (words with times, confidences and
speakers, plus a loudness envelope for the waveform)."""

import tempfile
from pathlib import Path

from backend.core.config import get_settings
from backend.core.errors import InvalidFile
from backend.document_ir.models import AudioLocation, AudioRegion, ExtractLimits, ExtractResult
from backend.extraction.progress import report
from backend.transcription import media
from backend.transcription.blocks import paragraph_blocks
from backend.transcription.speech import recognise, transcript_json

SPEECH = 0.97  # share of the progress bar for recognition; the playback copy takes the rest


def extract_audio(path: Path, limits: ExtractLimits) -> ExtractResult:
    max_ms = get_settings().max_audio_minutes * 60_000
    if limits.max_minutes is not None:
        max_ms = min(max_ms, limits.max_minutes * 60_000)
    info = media.probe(path)
    if info.duration_ms > max_ms:
        raise media.too_long(max_ms)
    speech = recognise(path, info, max_ms, lambda f, label: report(SPEECH * f, label))
    if speech is None:
        raise InvalidFile("no_speech", "No speech was found in this recording.")
    t = speech.transcript
    blocks = paragraph_blocks(t, speech.paragraphs, "aud", audio_location)
    if sum(len(b.content) for b in blocks) > limits.max_chars:
        raise InvalidFile("too_much_text", "This recording holds more speech than allowed.")

    report(SPEECH, "Preparing playback")
    with tempfile.TemporaryDirectory(prefix="everydoc-audio-") as tmp:
        out = Path(tmp) / "audio.m4a"
        media.playback(path, out)
        playable = out.read_bytes()
    report(1.0, "Transcribed")
    return ExtractResult(
        page_count=None,
        blocks=blocks,
        renditions={"audio.m4a": playable, "transcript.json": transcript_json(t, speech.paragraphs, speech.peaks)},
        metadata={
            "duration_ms": t.duration,
            "speakers": t.speakers,
            "language": t.language,
            "codec": info.codec,
            "container": info.container,
            "asr": {
                "engine": speech.engine,
                "diarization": speech.diarization,
                "words": len(t.words),
                "low_confidence_words": speech.low_words,
            },
        },
    )


def audio_location(start: int, end: int, first: int, last: int) -> AudioLocation:
    return AudioLocation(regions=[AudioRegion(start_ms=start, end_ms=end, word_start=first, word_end=last)])
