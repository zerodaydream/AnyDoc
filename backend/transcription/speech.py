"""A recording's speech -> transcript: decode, VAD, diarization, recognition (ADR-0014). Format-free: audio and video
call it on their file and lay out blocks and renditions themselves. Runs in the sandbox."""

import gc
import gzip
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.core.config import get_settings
from backend.transcription import diarize, engine, media, models
from backend.transcription.blocks import Paragraph, paragraphs
from backend.transcription.types import Transcript

LOW_WORD = 0.7  # word confidence below this is marked in the viewer (spike: ~60% of such words were wrong on noise)
# Share of the progress bar per step, from measured speed (diarization ~0.24 x real time, recognition ~0.12).
DECODE, DIARIZE = 0.03, 0.6

Report = Callable[[float, str], None]


@dataclass(slots=True)
class Speech:
    transcript: Transcript
    paragraphs: list[Paragraph]
    peaks: list[int]  # loudness envelope for the waveform
    engine: str
    diarization: str | None

    @property
    def low_words(self) -> int:
        return sum(w.conf < LOW_WORD for w in self.transcript.words)


def recognise(path: Path, info: media.Probe, max_ms: int, report: Report) -> Speech | None:
    """The first audio stream's speech, or None when nothing was said. `report` gets 0..1 of this work."""
    s = get_settings()
    report(0.0, "Opening the recording")
    audio = media.decode(path, info.duration_ms, max_ms)
    duration = len(audio) * 1000 // media.SR
    spans = engine.speech_spans(audio)
    if not spans:
        return None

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
            asr_from + (1 - asr_from) * f, f"Transcribing: {clock(int(f * duration))} of {clock(duration)}"
        ),
    )
    if not words:
        return None
    speakers = diarize.assign(words, turns)
    t = Transcript(words=words, duration=duration, speakers=speakers, language=s.asr_language)
    return Speech(
        transcript=t,
        paragraphs=paragraphs(words),
        peaks=media.peaks(audio),
        engine=recogniser.name,
        diarization=diarize.ENGINE if s.diarization_enabled else None,
    )


def transcript_json(t: Transcript, paras: list[Paragraph], peaks: list[int]) -> bytes:
    """The transcript rendition viewers read: paragraphs of [text, start_ms, end_ms, confidence] words (indexed in
    order, as AudioRegion counts them), speakers, and the loudness envelope."""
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


def clock(ms: int) -> str:
    """12:04, or 1:02:13 past an hour."""
    s = ms // 1000
    h, m = divmod(s // 60, 60)
    return f"{h}:{m:02d}:{s % 60:02d}" if h else f"{m}:{s % 60:02d}"
