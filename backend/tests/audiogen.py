"""Test recordings and stand-in speech engines. Bursts of tone separated by silence give known speech stretches;
the fakes turn each stretch into scripted words, so tests never need the real models."""

import io
import subprocess
import wave
from pathlib import Path

import numpy as np

from backend.transcription.media import SR, Audio
from backend.transcription.types import SpeakerTurn, Word


def tones(bursts: list[tuple[float, float]], total_s: float, sr: int = SR) -> bytes:
    """16-bit mono WAV: a 220 Hz tone (with harmonics, so VAD-like energy) inside each (start_s, end_s) burst."""
    t = np.arange(int(total_s * sr)) / sr
    x = np.zeros_like(t)
    for s, e in bursts:
        m = (t >= s) & (t < e)
        x[m] = 0.3 * np.sin(2 * np.pi * 220 * t[m]) + 0.1 * np.sin(2 * np.pi * 660 * t[m])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def convert(wav: bytes, tmp: Path, ext: str) -> bytes:
    """The same recording in another container (mp3, m4a, flac, ogg, opus, webm), made by ffmpeg."""
    src, out = tmp / "in.wav", tmp / f"out.{ext}"
    src.write_bytes(wav)
    codec = {"opus": ["-c:a", "libopus"], "webm": ["-c:a", "libopus"], "ogg": ["-c:a", "libopus"]}.get(ext, [])
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), *codec, str(out)], check=True)
    return out.read_bytes()


class FakeRecogniser:
    """Scripted words for each speech stretch, spread evenly over it. `script[i]` is for the i-th stretch."""

    name = "fake-asr"

    def __init__(self, script: list[str], conf: float = 0.95) -> None:
        self.script, self.conf, self.calls = script, conf, 0

    def words(self, audio: Audio, offset: int) -> list[Word]:
        text = self.script[self.calls] if self.calls < len(self.script) else ""
        self.calls += 1
        parts = text.split()
        start, dur = offset * 1000 // SR, len(audio) * 1000 // SR
        step = dur // max(1, len(parts))
        return [Word(p, start + i * step, start + (i + 1) * step - 20, self.conf) for i, p in enumerate(parts)]


class FakeDiarizer:
    name = "fake-diarizer"

    def __init__(self, turns: list[SpeakerTurn]) -> None:
        self._turns = turns

    def turns(self, audio: Audio, progress: object) -> list[SpeakerTurn]:
        return self._turns


def energy_spans(audio: Audio) -> list[tuple[int, int]]:
    """Stand-in for Silero VAD: stretches of 20 ms frames louder than a fixed level."""
    frame = SR // 50
    n = len(audio) // frame
    loud = np.abs(audio[: n * frame]).reshape(n, frame).max(axis=1) > 0.05
    spans: list[tuple[int, int]] = []
    for i, on in enumerate(loud):
        if on and (i == 0 or not loud[i - 1]):
            spans.append((i * frame, 0))
        if on and (i == n - 1 or not loud[i + 1]):
            spans[-1] = (spans[-1][0], (i + 1) * frame)
    return spans
