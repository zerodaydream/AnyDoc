"""Test videos with known truth: still frames (slides drawn by ocrgen, or noise for a picture without text) shown for
set seconds, an optional soundtrack, any codec and container ffmpeg writes."""

import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

from backend.tests.ocrgen import text_page

SIZE = (1280, 720)


def slide(heading: str, lines: list[str]) -> Image.Image:
    return text_page(lines, size=SIZE, pt=40, heading=heading)[0]


def picture(seed: int = 1) -> Image.Image:
    """Smooth colour blobs: a photo-like frame with no text."""
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 255, (9, 16, 3), dtype=np.uint8)
    return Image.fromarray(small).resize(SIZE, Image.Resampling.BICUBIC)


def video(
    tmp: Path,
    stills: list[tuple[Image.Image, float]],
    sound: bytes | None = None,
    name: str = "talk.mp4",
    codec: list[str] | None = None,
) -> bytes:
    """`stills` as (frame, seconds) in order; `sound` a WAV laid under them. Default codec H.264 + AAC."""
    lines = []
    for i, (img, secs) in enumerate(stills):
        p = tmp / f"still{i}.png"
        img.save(p)
        lines.append(f"file '{p}'\nduration {secs}\n")
    lines.append(f"file '{tmp / f'still{len(stills) - 1}.png'}'\n")  # the concat demuxer drops the last duration
    (tmp / "stills.txt").write_text("".join(lines))
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(tmp / "stills.txt")]
    if sound is not None:
        (tmp / "sound.wav").write_bytes(sound)
        cmd += ["-i", str(tmp / "sound.wav"), "-shortest"]
    cmd += ["-vf", "fps=25,format=yuv420p", *(codec or ["-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac"])]
    out = tmp / name
    subprocess.run([*cmd, str(out)], check=True)
    return out.read_bytes()
