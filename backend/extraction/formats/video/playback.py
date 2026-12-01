"""The copy the viewer plays: H.264 + AAC in MP4 with the index up front, so every browser plays and seeks it (D21).
Originals already in those codecs are remuxed (seconds, no quality loss); others are transcoded, the short side
at most 720 px. Metadata (phone GPS, names) and subtitle/data streams are left out. Runs in the sandbox."""

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.core.errors import InvalidFile
from backend.transcription.media import binary

PLAYABLE_VIDEO = {"h264"}  # VP9/AV1/HEVC play unevenly across browsers (Safari: WebKit bug 216652 and others)
PLAYABLE_PIX = {"yuv420p", "yuvj420p"}  # 10-bit or 4:2:2 H.264 does not play in browsers
PLAYABLE_AUDIO = {"aac", "mp3"}
SHORT_SIDE = 720


def how(video: dict[str, Any], audio: dict[str, Any] | None) -> str:
    """How to make the playback copy: "remux" (copy both), "audio" (convert only the sound) or "transcode"."""
    if video.get("codec_name") not in PLAYABLE_VIDEO or video.get("pix_fmt") not in PLAYABLE_PIX:
        return "transcode"
    return "remux" if audio is None or audio.get("codec_name") in PLAYABLE_AUDIO else "audio"


def target(size: tuple[int, int]) -> tuple[int, int]:
    """Transcode size: the upright `size` with its short side capped at SHORT_SIDE, even numbers."""
    w, h = size
    scale = min(1.0, SHORT_SIDE / min(w, h))
    return max(2, round(w * scale / 2) * 2), max(2, round(h * scale / 2) * 2)


def make(
    path: Path,
    out: Path,
    mode: str,
    size: tuple[int, int],
    duration_ms: int,
    on_progress: Callable[[float], None],
) -> None:
    """Write the playback copy to `out`, reporting 0..1 from ffmpeg's progress lines."""
    cmd = [binary("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0?"]
    if mode == "transcode":
        w, h = target(size)
        cmd += ["-vf", f"scale={w}:{h}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26"]
        cmd += ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k"]
    else:
        cmd += ["-c:v", "copy", *(["-c:a", "copy"] if mode == "remux" else ["-c:a", "aac", "-b:a", "128k"])]
    cmd += ["-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart"]
    cmd += ["-progress", "pipe:1", "-nostats", "-f", "mp4", str(out)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)  # noqa: S603
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            key, _, value = line.partition("=")
            if key == "out_time_us" and value.strip().isdigit():
                on_progress(min(1.0, int(value) / 1000 / max(1, duration_ms)))
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        raise InvalidFile("malformed_video", "This video couldn't be converted for playback.")
