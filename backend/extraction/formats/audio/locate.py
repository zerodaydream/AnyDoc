"""Map a verified char span of a transcript block to times and word indices, from the block's own word spans."""

from typing import Any

from backend.document_ir.models import AudioLocation, AudioRegion


def locate_audio(
    content: str, page: int | None, format_metadata: dict[str, Any], start: int, end: int
) -> AudioLocation:
    spans = format_metadata["words"]
    hit = [i for i, (cs, ce, _, _) in enumerate(spans) if ce > start and cs < end] or [0]  # a quote of the label only
    first, last = spans[hit[0]], spans[hit[-1]]
    base = format_metadata["first"]
    region = AudioRegion(start_ms=first[2], end_ms=last[3], word_start=base + hit[0], word_end=base + hit[-1] + 1)
    return AudioLocation(regions=[region], speaker=format_metadata.get("speaker"), char_start=start, char_end=end)


def clock(ms: int) -> str:
    """12:04, or 1:02:13 past an hour."""
    s = ms // 1000
    h, m = divmod(s // 60, 60)
    return f"{h}:{m:02d}:{s % 60:02d}" if h else f"{m}:{s % 60:02d}"


def label_audio(location: dict[str, Any]) -> str:
    r = location["regions"][0]
    when = clock(r["start_ms"]) + ("" if r["end_ms"] - r["start_ms"] < 1000 else f"–{clock(r['end_ms'])}")
    return f"{location['speaker']}, {when}" if location.get("speaker") else when
