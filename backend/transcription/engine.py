"""Speech -> words with timings and confidence, on sherpa-onnx (CPU, ONNX). ADR-0014, evidence D20.

Three swappable roles (brief §8A): a `Transcriber` (Parakeet TDT 0.6B v2), an `Aligner` (none needed: Parakeet's
own word starts measured 26 ms median error), and a `Diarizer` (diarize.py). Silero VAD cuts the recording into
speech stretches of at most MAX_SPEECH_S, so long recordings are decoded piece by piece. Runs in the sandbox.
"""

import math
from collections.abc import Callable
from typing import Any, Protocol

import numpy as np

from backend.core.config import get_settings
from backend.transcription import models
from backend.transcription.media import SR, Audio
from backend.transcription.types import Word

MAX_SPEECH_S = 30.0  # longest stretch handed to the recogniser at once
_VAD_WINDOW = 512  # samples per VAD step (Silero at 16 kHz)
# The VAD opens a stretch a little late, clipping a word's first sound: owner call "Parker" read as "Harker" (P at
# 53%); with 100-500 ms of context it read "Parker" at 99%. Each stretch gets this much either side.
PAD_MS = 200
ENGINE = "parakeet-tdt-0.6b-v2-int8 (sherpa-onnx)"

Progress = Callable[[float], None]
Span = tuple[int, int]  # samples [start, end)


class Transcriber(Protocol):
    name: str

    def words(self, audio: Audio, offset: int) -> list[Word]:
        """One speech stretch -> words; `offset` is the stretch's first sample in the recording."""
        ...


class Aligner(Protocol):
    def align(self, audio: Audio, words: list[Word]) -> list[Word]:
        """Better word timings for an engine whose own are missing or too coarse."""
        ...


def speech_spans(audio: Audio) -> list[Span]:
    """Silero VAD over the whole recording: speech stretches, each at most MAX_SPEECH_S."""
    import sherpa_onnx as so

    cfg = so.VadModelConfig()
    cfg.silero_vad.model = str(models.ensure(models.VAD) / next(iter(models.VAD.files)))
    cfg.silero_vad.min_silence_duration = 0.25
    cfg.silero_vad.min_speech_duration = 0.25
    cfg.silero_vad.max_speech_duration = MAX_SPEECH_S
    cfg.sample_rate = SR
    cfg.num_threads = 1
    vad = so.VoiceActivityDetector(cfg, buffer_size_in_seconds=MAX_SPEECH_S * 2)
    spans: list[Span] = []

    def drain() -> None:
        while not vad.empty():
            seg = vad.front
            spans.append((seg.start, seg.start + len(seg.samples)))
            vad.pop()

    for i in range(0, len(audio), _VAD_WINDOW):
        vad.accept_waveform(audio[i : i + _VAD_WINDOW])
        drain()
    vad.flush()
    drain()
    return pad(spans, len(audio))


def pad(spans: list[Span], n: int) -> list[Span]:
    """Widen each stretch by PAD_MS, never past the middle of the gap to its neighbour (no word decoded twice) nor
    outside the recording's `n` samples."""
    p = PAD_MS * SR // 1000
    out: list[Span] = []
    for i, (s, e) in enumerate(spans):
        lo = (spans[i - 1][1] + s) // 2 if i else 0
        hi = (e + spans[i + 1][0]) // 2 if i + 1 < len(spans) else n
        out.append((max(lo, s - p), min(hi, e + p)))
    return out


class Parakeet:
    """NVIDIA Parakeet TDT 0.6B v2 (English, CC-BY-4.0), int8. Punctuated, cased text; per-token start, duration and
    log-probability, from which words get their times and confidence."""

    name = ENGINE

    def __init__(self) -> None:
        import sherpa_onnx as so

        d = models.ensure(models.PARAKEET)
        self._rec: Any = so.OfflineRecognizer.from_transducer(
            encoder=str(d / "encoder.int8.onnx"),
            decoder=str(d / "decoder.int8.onnx"),
            joiner=str(d / "joiner.int8.onnx"),
            tokens=str(d / "tokens.txt"),
            num_threads=get_settings().asr_threads,
            model_type="nemo_transducer",
        )

    def words(self, audio: Audio, offset: int) -> list[Word]:
        stream = self._rec.create_stream()
        stream.accept_waveform(SR, audio)
        self._rec.decode_stream(stream)
        r = stream.result
        return tokens_to_words(list(r.tokens), list(r.timestamps), list(r.durations), list(r.ys_log_probs), offset)


def tokens_to_words(
    tokens: list[str], starts: list[float], durations: list[float], logprobs: list[float], offset: int
) -> list[Word]:
    """SentencePiece pieces -> words: a piece starting with a space opens a word. Times are seconds from the stretch
    start; a word ends where its last piece ends, never after the next word starts."""
    base = offset * 1000 / SR
    out: list[Word] = []
    lps: list[float] = []
    for i, tok in enumerate(tokens):
        if tok.startswith(" ") or not out:
            if out:
                out[-1].conf = math.exp(sum(lps) / len(lps))
            out.append(Word(tok.strip(), round(base + starts[i] * 1000), 0, 0.0))
            lps = []
        else:
            out[-1].text += tok
        lps.append(logprobs[i])
        out[-1].end = round(base + (starts[i] + durations[i]) * 1000)
    if out:
        out[-1].conf = math.exp(sum(lps) / len(lps))
    for a, b in zip(out, out[1:], strict=False):
        a.end = max(a.start + 1, min(a.end, b.start))
    return [w for w in out if w.text]


def transcribe(audio: Audio, spans: list[Span], engine: Transcriber, progress: Progress) -> list[Word]:
    """Every speech stretch through the recogniser, in order. Progress is speech seconds done / total."""
    total = sum(e - s for s, e in spans) or 1
    done = 0
    words: list[Word] = []
    for s, e in spans:
        words += engine.words(np.ascontiguousarray(audio[s:e]), s)
        done += e - s
        progress(done / total)
    return words
