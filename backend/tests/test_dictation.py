"""Live dictation: phrases seal at pauses, drafts show the phrase being spoken, the socket protocol and its limits.
Stand-ins replace Silero and Parakeet: a tone burst is speech, and each decoded clip with sound reads "hello"."""

import io
import json
import wave
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.core.config import get_settings
from backend.tests.audiogen import tones
from backend.transcription import live
from backend.transcription.media import SR, Audio

WIN = 512


class EnergyVad:
    """Silero's streaming interface over loudness: a phrase ends after 0.5 s of quiet."""

    def __init__(self) -> None:
        self.n, self.start, self.quiet, self.done = 0, -1, 0, []  # type: ignore[var-annotated]

    def accept_waveform(self, x: Audio) -> None:
        loud = float(np.abs(x).mean()) > 0.01
        if loud and self.start < 0:
            self.start = self.n
        self.quiet = 0 if loud else self.quiet + len(x)
        self.n += len(x)
        if self.start >= 0 and self.quiet >= SR // 2:
            self._close(self.n - self.quiet)

    def _close(self, end: int) -> None:
        self.done.append(SimpleNamespace(start=self.start, samples=np.zeros(end - self.start)))
        self.start = -1

    def is_speech_detected(self) -> bool:
        return self.start >= 0

    @property
    def current_segment(self) -> Any:
        return SimpleNamespace(start=self.start)

    def empty(self) -> bool:
        return not self.done

    @property
    def front(self) -> Any:
        return self.done[0]

    def pop(self) -> None:
        self.done.pop(0)

    def flush(self) -> None:
        if self.start >= 0:
            self._close(self.n)


@pytest.fixture(autouse=True)
def stand_ins(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    decoded: list[int] = []

    async def decode(audio: Audio) -> str:
        decoded.append(len(audio))
        return "hello" if float(np.abs(audio).max(initial=0)) > 0.05 else ""

    monkeypatch.setattr(live, "_vad", EnergyVad)
    monkeypatch.setattr(live, "_decode", decode)
    return decoded


def pcm(bursts: list[tuple[float, float]], total_s: float) -> bytes:
    with wave.open(io.BytesIO(tones(bursts, total_s))) as w:
        return w.readframes(w.getnframes())


def as_float(data: bytes) -> Audio:
    return np.frombuffer(data, "<i2").astype(np.float32) / np.float32(32768)


async def test_phrases_seal_at_pauses_and_drafts_show_the_current_one(stand_ins: list[int]) -> None:
    d = live.LiveDictation(30)
    audio = as_float(pcm([(0.5, 1.5), (2.5, 3.5)], 4.5))
    seen: list[str] = []
    for i in range(0, len(audio), SR // 10):  # 100 ms frames, as the browser sends them
        d.feed(audio[i : i + SR // 10])
        if (text := await d.update()) is not None:
            seen.append(text)
    assert seen == ["hello", "hello hello"]  # the draft, then the second phrase; sealing changes nothing shown
    assert max(stand_ins) < 2 * SR  # a draft decodes only the current phrase, never the whole recording
    assert await d.finish() == "hello"  # a short dictation is decoded again whole


async def test_audio_past_the_limit_is_dropped() -> None:
    d = live.LiveDictation(1)
    d.feed(as_float(pcm([(0, 2)], 2)))
    assert d.full and d.n == SR


def _connect(client: TestClient) -> Any:
    return client.websocket_connect("/api/dictation")


def test_socket_streams_text_then_final() -> None:
    client = TestClient(app)
    data = pcm([(0.2, 1.2)], 2.0)
    with _connect(client) as ws:
        ws.send_text(json.dumps({"token": None}))
        for i in range(0, len(data), SR // 5):  # 100 ms of int16
            ws.send_bytes(data[i : i + SR // 5])
        ws.send_text(json.dumps({"type": "stop"}))
        msgs = []
        while not msgs or msgs[-1]["type"] != "final":
            msgs.append(ws.receive_json())
    assert msgs[-1] == {"type": "final", "text": "hello"}
    assert all(m["type"] == "text" for m in msgs[:-1])


def test_one_dictation_per_person_and_a_closed_one_frees_its_slot() -> None:
    client = TestClient(app)
    with _connect(client) as first:
        first.send_text(json.dumps({"token": None}))
        first.send_bytes(pcm([], 0.1))
        with _connect(client) as second:
            second.send_text(json.dumps({"token": None}))
            assert second.receive_json()["type"] == "error"  # same person, already dictating
        first.send_text(json.dumps({"type": "stop"}))
        assert first.receive_json() == {"type": "final", "text": ""}
    with _connect(client) as again:
        again.send_text(json.dumps({"token": None}))
        again.send_text(json.dumps({"type": "stop"}))
        assert again.receive_json()["type"] == "final"


def test_turned_off_and_unauthenticated(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(app)
    monkeypatch.setattr(get_settings(), "dictation_enabled", False)
    with _connect(client) as ws:
        ws.send_text(json.dumps({"token": None}))
        assert "turned off" in ws.receive_json()["message"]
    monkeypatch.setattr(get_settings(), "auth_provider", "supabase")
    with _connect(client) as ws:
        ws.send_text(json.dumps({}))
        assert "Sign in" in ws.receive_json()["message"]
