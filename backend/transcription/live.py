"""Live dictation on Parakeet, which only decodes whole clips: the phrase being spoken is re-decoded every few hundred
ms, and Silero VAD seals a phrase at a pause so its text stops changing. Evidence D31.

Audio is raw 16 kHz PCM from the browser (nothing to parse), so it runs in the API process, not the sandbox.
"""

import asyncio
from functools import lru_cache
from typing import Any

import numpy as np

from backend.core.config import get_settings
from backend.transcription import models
from backend.transcription.engine import MAX_SPEECH_S, PAD_MS, Parakeet
from backend.transcription.media import SR, Audio

PHRASE_MAX_S = 8.0  # the VAD seals longer speech, so one draft decode stays under ~0.6 s on the M2
_WINDOW = 512  # samples per VAD step (Silero at 16 kHz)
_PAD = PAD_MS * SR // 1000


@lru_cache(maxsize=1)
def recogniser() -> Parakeet:
    """One Parakeet per process (~0.9 GB, ~3 s to load), shared by every dictation."""
    return Parakeet()


@lru_cache(maxsize=1)
def _gate() -> asyncio.Semaphore:
    """Decodes running at once in this process; the rest wait their turn."""
    return asyncio.Semaphore(get_settings().dictation_concurrency)


async def _decode(audio: Audio) -> str:
    if len(audio) < SR // 10:
        return ""
    async with _gate():
        rec = await asyncio.to_thread(recogniser)
        words = await asyncio.to_thread(rec.words, audio, 0)
    return " ".join(w.text for w in words)


def _vad() -> Any:
    import sherpa_onnx as so

    cfg = so.VadModelConfig()
    cfg.silero_vad.model = str(models.ensure(models.VAD) / next(iter(models.VAD.files)))
    cfg.silero_vad.min_silence_duration = 0.5  # a breath inside a sentence doesn't seal the phrase
    cfg.silero_vad.min_speech_duration = 0.25
    cfg.silero_vad.max_speech_duration = PHRASE_MAX_S
    cfg.sample_rate = SR
    cfg.num_threads = 1
    return so.VoiceActivityDetector(cfg, buffer_size_in_seconds=PHRASE_MAX_S * 4)


class LiveDictation:
    """One connection's audio. `feed` takes PCM as it arrives; `update` returns the text so far as it changes."""

    def __init__(self, max_s: float) -> None:
        self._audio: Audio = np.zeros(int(max_s * SR), np.float32)
        self.n = 0  # samples received
        self._vad = _vad()
        self._vad_at = 0  # samples handed to the VAD
        self._closed: list[tuple[int, int]] = []  # phrases the VAD ended, not yet decoded
        self._sealed: list[str] = []
        self._sealed_to = 0  # audio before this sample is in `_sealed`
        self._shown = ""

    @property
    def full(self) -> bool:
        return self.n == len(self._audio)

    def feed(self, pcm: Audio) -> None:
        """Keep what fits in `max_s`; the caller stops once `full`."""
        take = min(len(pcm), len(self._audio) - self.n)
        self._audio[self.n : self.n + take] = pcm[:take]
        self.n += take
        while self._vad_at + _WINDOW <= self.n:
            self._vad.accept_waveform(self._audio[self._vad_at : self._vad_at + _WINDOW])
            self._vad_at += _WINDOW
            self._drain()

    def _drain(self) -> None:
        while not self._vad.empty():
            seg = self._vad.front
            self._closed.append((seg.start, seg.start + len(seg.samples)))
            self._vad.pop()

    def _clip(self, start: int, end: int) -> Audio:
        """Speech with PAD_MS either side (the VAD opens late), never back into sealed audio."""
        return self._audio[max(self._sealed_to, start - _PAD) : min(self.n, end + _PAD)].copy()

    async def update(self) -> str | None:
        """Seal phrases the VAD ended, then redraft the one being spoken. None when the text didn't change."""
        while self._closed:
            start, end = self._closed[0]
            text = await _decode(self._clip(start, end))
            self._closed.pop(0)  # only once decoded: a cancelled update loses nothing
            self._sealed_to = min(self.n, end + _PAD)
            if text:
                self._sealed.append(text)
        draft = ""
        if self._vad.is_speech_detected():
            draft = await _decode(self._clip(self._vad.current_segment.start, self.n))
        text = " ".join([*self._sealed, draft]).strip()
        if text == self._shown:
            return None
        self._shown = text
        return text

    async def finish(self) -> str:
        """Final text: short dictations are decoded again whole, so punctuation and casing read as one passage."""
        self._vad.flush()
        self._drain()
        if self.n <= MAX_SPEECH_S * SR:
            return await _decode(self._audio[: self.n].copy())
        self._shown = ""
        await self.update()
        return " ".join(self._sealed).strip()
