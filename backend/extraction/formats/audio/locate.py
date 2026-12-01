"""Map a verified char span of a transcript block to times and word indices, from the block's own word spans."""

from typing import Any

from backend.document_ir.models import AudioLocation, AudioRegion


def locate_audio(
    content: str, page: int | None, format_metadata: dict[str, Any], start: int, end: int
) -> AudioLocation:
    spans = format_metadata["words"]
    hit = [i for i, sp in enumerate(spans) if sp[1] > start and sp[0] < end] or [0]  # a quote of the label only
    first, last = spans[hit[0]], spans[hit[-1]]
    if len(first) > 4:  # [.., word_start, word_end]: recogniser word indices, kept through corrections
        w0, w1 = first[4], last[5]
    else:  # blocks written before corrections: one span per word, numbered from the paragraph's first
        w0, w1 = format_metadata["first"] + hit[0], format_metadata["first"] + hit[-1] + 1
    region = AudioRegion(start_ms=first[2], end_ms=last[3], word_start=w0, word_end=w1)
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
