"""Recording -> transcript IR blocks via local speech recognition and speaker diarization (ADR-0014). Runs in the
sandbox. Renditions: `audio.m4a` (what the viewer plays) and `transcript.json` (words with times, confidences and
speakers, plus a loudness envelope for the waveform)."""

import gc
import gzip
import json
import tempfile
from pathlib import Path
from typing import Any

from backend.core.config import get_settings
from backend.core.errors import InvalidFile
from backend.document_ir.models import AudioLocation, AudioRegion, ExtractLimits, ExtractResult
from backend.extraction.formats.audio.locate import clock
from backend.extraction.progress import report
from backend.transcription import diarize, engine, media, models
from backend.transcription.blocks import Paragraph, paragraph_blocks, paragraphs
from backend.transcription.types import Transcript

LOW_WORD = 0.7  # word confidence below this is marked in the viewer (spike: ~60% of such words were wrong on noise)
# Share of the progress bar per step, from measured speed (diarization ~0.24 x real time, recognition ~0.12).
DECODE, DIARIZE = 0.03, 0.6


def extract_audio(path: Path, limits: ExtractLimits) -> ExtractResult:
    s = get_settings()
    max_ms = s.max_audio_minutes * 60_000
    info = media.probe(path)
    if info.duration_ms > max_ms:
        raise media.too_long(max_ms)
    report(0.0, "Opening the recording")
    audio = media.decode(path, info.duration_ms, max_ms)
    duration = len(audio) * 1000 // media.SR
    spans = engine.speech_spans(audio)
    if not spans:
        raise InvalidFile("no_speech", "No speech was found in this recording.")

    turns = []
    asr_from = DECODE
    if s.diarization_enabled:
        report(DECODE, "Telling the voices apart")
        diarizer = diarize.Pyannote()
        turns = diarizer.turns(audio, lambda f: report(DECODE + (DIARIZE - DECODE) * f, "Telling the voices apart"))
        del diarizer
        gc.collect()  # free the diarization models before the recogniser loads
        asr_from = DIARIZE

    def fetching(m: models.Model) -> None:
        report(asr_from, f"Getting the speech model ready (first use, {m.size_mb} MB)")

    report(asr_from, "Transcribing")
    models.ensure(models.PARAKEET, fetching)
    recogniser = engine.Parakeet()
    words = engine.transcribe(
        audio,
        spans,
        recogniser,
        lambda f: report(
            asr_from + (0.97 - asr_from) * f, f"Transcribing: {clock(int(f * duration))} of {clock(duration)}"
        ),
    )
    if not words:
        raise InvalidFile("no_speech", "No words could be made out in this recording.")
    speakers = diarize.assign(words, turns)
    t = Transcript(words=words, duration=duration, speakers=speakers, language=s.asr_language)
    paras = paragraphs(words)
    blocks = paragraph_blocks(t, paras, "aud", audio_location)
    if sum(len(b.content) for b in blocks) > limits.max_chars:
        raise InvalidFile("too_much_text", "This recording holds more speech than allowed.")

    report(0.97, "Preparing playback")
    with tempfile.TemporaryDirectory(prefix="anydoc-audio-") as tmp:
        out = Path(tmp) / "audio.m4a"
        media.playback(path, out)
        playable = out.read_bytes()
    report(1.0, "Transcribed")
    low = sum(w.conf < LOW_WORD for w in words)
    return ExtractResult(
        page_count=None,
        blocks=blocks,
        renditions={"audio.m4a": playable, "transcript.json": _transcript_json(t, paras, media.peaks(audio))},
        metadata={
            "duration_ms": duration,
            "speakers": speakers,
            "language": t.language,
            "codec": info.codec,
            "container": info.container,
            "asr": {
                "engine": recogniser.name,
                "diarization": diarize.ENGINE if s.diarization_enabled else None,
                "words": len(words),
                "low_confidence_words": low,
            },
        },
    )


def audio_location(start: int, end: int, first: int, last: int) -> AudioLocation:
    return AudioLocation(regions=[AudioRegion(start_ms=start, end_ms=end, word_start=first, word_end=last)])


def _transcript_json(t: Transcript, paras: list[Paragraph], peaks: list[int]) -> bytes:
    """What the viewer needs: paragraphs of [text, start_ms, end_ms, confidence] words (indexed in order, as
    AudioRegion counts them), speakers, and the loudness envelope."""
    doc: dict[str, Any] = {
        "duration": t.duration,
        "speakers": t.speakers,
        "language": t.language,
        "low": LOW_WORD,
        "peaks_per_s": media.PEAKS_PER_S,
        "peaks": peaks,
        "paragraphs": [
            {
                "speaker": p.speaker if t.speakers > 1 else None,
                "words": [[w.text, w.start, w.end, round(w.conf, 3)] for w in p.words],
            }
            for p in paras
        ],
    }
    return gzip.compress(json.dumps(doc, separators=(",", ":")).encode(), mtime=0)
