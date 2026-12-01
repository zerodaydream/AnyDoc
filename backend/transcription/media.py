"""FFmpeg as a separate program (never linked): probe a recording, decode it to 16 kHz mono, make the playback copy.
Runs in the sandbox. The upload's name never reaches a command line; ffmpeg reads the stored file by path."""

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from backend.core.config import get_settings
from backend.core.errors import InvalidFile

SR = 16_000
PEAKS_PER_S = 10  # waveform resolution in the viewer
_READ = SR * 4 * 30  # decode pipe read size: 30 s of float32
_PROBE_TIMEOUT_S = 30

Audio = NDArray[np.float32]


@dataclass(frozen=True, slots=True)
class Probe:
    duration_ms: int
    codec: str
    container: str
    channels: int
    sample_rate: int


def binary(name: str) -> str:
    configured = getattr(get_settings(), f"{name}_path")
    found = configured if configured and Path(configured).is_file() else shutil.which(name)
    if not found:
        raise InvalidFile("audio_unavailable", "This server can't read audio right now (its audio decoder is missing).")
    return found


def ffprobe(path: Path) -> dict[str, Any]:
    """ffprobe's view of a media file: {"format": {...}, "streams": [...]}. Damaged files are refused."""
    cmd = [binary("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=_PROBE_TIMEOUT_S, check=True)  # noqa: S603
        info: dict[str, Any] = json.loads(out.stdout)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
        raise InvalidFile("malformed_audio", "This recording couldn't be opened: the file is damaged.") from e
    return info


def first_stream(info: dict[str, Any], kind: str) -> dict[str, Any] | None:
    return next((s for s in info.get("streams", []) if s.get("codec_type") == kind), None)


def probe(path: Path, info: dict[str, Any] | None = None) -> Probe:
    """Container, codec and duration of the first audio stream; refuses files with no audio."""
    info = info or ffprobe(path)
    stream = first_stream(info, "audio")
    if stream is None:
        raise InvalidFile("no_audio", "This file has no sound to transcribe.")
    seconds = float(stream.get("duration") or info.get("format", {}).get("duration") or 0)
    return Probe(
        duration_ms=int(seconds * 1000),
        codec=str(stream.get("codec_name", "")),
        container=str(info.get("format", {}).get("format_name", "")),
        channels=int(stream.get("channels") or 0),
        sample_rate=int(stream.get("sample_rate") or 0),
    )


def decode(path: Path, duration_ms: int, max_ms: int) -> Audio:
    """The whole recording as 16 kHz mono float32, read from ffmpeg's pipe in 30 s pieces into one buffer.
    Kept whole on purpose: speaker clustering compares voices across the entire recording (~230 MB an hour).
    Stops at `max_ms` even when the header claims less (a lying header must not fill memory)."""
    cmd = [binary("ffmpeg"), "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0", "-vn"]
    cmd += ["-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    buf = np.empty(int(duration_ms / 1000 * SR * 1.02) + SR, dtype=np.float32)
    n = 0
    # stderr is dropped: a damaged file can print without end, and an unread pipe would stall ffmpeg.
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)  # noqa: S603 - fixed argv
    assert proc.stdout is not None
    try:
        while chunk := proc.stdout.read(_READ):
            samples = np.frombuffer(chunk[: len(chunk) - len(chunk) % 4], dtype=np.float32)
            if (n + len(samples)) * 1000 > max_ms * SR:
                raise too_long(max_ms)
            if n + len(samples) > len(buf):  # the header understated the length: grow by half
                buf = np.resize(buf, max(n + len(samples), int(len(buf) * 1.5)))
            buf[n : n + len(samples)] = samples
            n += len(samples)
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if proc.returncode != 0 and n == 0:
        raise InvalidFile("malformed_audio", "This recording couldn't be decoded: the file is damaged.")
    return buf[:n]


def too_long(max_ms: int) -> InvalidFile:
    return InvalidFile("too_long", f"This recording is longer than the {max_ms // 60_000}-minute limit.")


def playback(path: Path, out: Path) -> None:
    """AAC in MP4 (plays in every browser, seeks exactly), mono 64 kbit/s: the copy the viewer plays and seeks."""
    cmd = [binary("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", str(path), "-map", "0:a:0", "-vn"]
    cmd += ["-ac", "1", "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", str(out)]
    try:
        subprocess.run(cmd, capture_output=True, check=True)  # noqa: S603 - fixed argv; the sandbox timeout bounds it
    except subprocess.CalledProcessError as e:
        raise InvalidFile("malformed_audio", "This recording couldn't be converted for playback.") from e


def peaks(audio: Audio) -> list[int]:
    """Loudness envelope for the waveform: the peak of each 1/PEAKS_PER_S s window, scaled to 0..100."""
    step = SR // PEAKS_PER_S
    n = len(audio) // step
    if n == 0:
        return []
    env = np.abs(audio[: n * step]).reshape(n, step).max(axis=1)
    top = float(np.percentile(env, 99.5)) or 1.0
    return [int(v) for v in np.clip(env / top * 100, 0, 100).round()]
