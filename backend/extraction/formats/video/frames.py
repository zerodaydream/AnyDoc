"""Scene frames from a video in one decode pass (spike D21): ffmpeg hands over one upright frame a second; a frame is
kept when the picture has changed and then holds still for a second (a new slide, a new screen), or after each
MOVING_EVERY_S of continuous motion (camera footage). Runs in the sandbox; holds two small frames at a time."""

import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from backend.core.errors import InvalidFile
from backend.transcription.media import binary

MAX_SIDE = 1920  # frames are read at most this long (OCR reads small slide text well at 1080p)
SMALL = (160, 90)  # change detection runs on a grey thumbnail this size
PIXEL_DELTA = 24  # a thumbnail pixel brighter or darker by more than this has moved
STILL = 0.002  # share of moved pixels under which the picture holds still (spike: slides 0, cursor blinks < 0.1%)
CHANGE = 0.004  # share over which it differs from the last kept frame (spike: a changed slide line ~1%)
MOVING_EVERY_S = 60  # continuous motion keeps a frame this often

Small = NDArray[np.int16]


def display_size(stream: dict[str, Any]) -> tuple[int, int]:
    """Upright picture size (rotation and non-square pixels applied), longest side capped, even numbers."""
    w, h = int(stream.get("width") or 0), int(stream.get("height") or 0)
    sar = str(stream.get("sample_aspect_ratio") or "1:1").split(":")
    if len(sar) == 2 and sar[0].isdigit() and sar[1].isdigit() and int(sar[1]) and int(sar[0]):
        w = round(w * int(sar[0]) / int(sar[1]))
    if abs(rotation(stream)) % 180 == 90:
        w, h = h, w
    if not w or not h:
        raise InvalidFile("malformed_video", "This video couldn't be opened: its picture size is missing.")
    scale = min(1.0, MAX_SIDE / max(w, h))
    return max(2, round(w * scale / 2) * 2), max(2, round(h * scale / 2) * 2)


def rotation(stream: dict[str, Any]) -> int:
    """Degrees the player turns the picture (phone videos), from the display matrix or the older `rotate` tag."""
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            return int(float(side["rotation"]))
    return int((stream.get("tags") or {}).get("rotate") or 0)


def _moved(a: Small, b: Small) -> float:
    return float(np.count_nonzero(np.abs(a - b) > PIXEL_DELTA)) / a.size


def sample(
    path: Path, size: tuple[int, int], duration_ms: int, on_progress: Callable[[float], None]
) -> Iterator[tuple[int, Image.Image]]:
    """Kept frames as (ms the picture appeared, upright RGB frame of `size`), in order. The first frame is kept."""
    w, h = size
    cmd = [binary("ffmpeg"), "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0", "-an", "-sn", "-dn"]
    cmd += ["-vf", f"fps=1,scale={w}:{h}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    # stderr is dropped: a damaged file can print without end, and an unread pipe would stall ffmpeg.
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)  # noqa: S603 - fixed argv
    assert proc.stdout is not None
    prev: Small | None = None
    last: Small | None = None
    last_t, n = 0, 0
    try:
        while len(buf := proc.stdout.read(w * h * 3)) == w * h * 3:
            t, n = n * 1000, n + 1
            img = Image.frombytes("RGB", size, buf)
            small = np.asarray(img.convert("L").resize(SMALL, Image.Resampling.BOX), dtype=np.int16)
            still = prev is not None and _moved(small, prev) < STILL
            if last is None or (_moved(small, last) > CHANGE and (still or t - last_t >= MOVING_EVERY_S * 1000)):
                yield (t - 1000 if still else t), img  # held still since the previous second
                last, last_t = small, t
            prev = small
            on_progress(min(1.0, t / max(1, duration_ms)))
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if n == 0:
        raise InvalidFile("malformed_video", "This video couldn't be decoded: the file is damaged.")
