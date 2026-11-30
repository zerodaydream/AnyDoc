"""Map a verified char span of an image block to normalised highlight rects, from the block's own word boxes."""

from typing import Any

from backend.document_ir.models import ImageLocation, ImageRegion


def locate_image(
    content: str, page: int | None, format_metadata: dict[str, Any], start: int, end: int
) -> ImageLocation:
    assert page is not None, "image blocks always carry a page"
    rects: list[list[float]] = []
    for w_start, w_end, x0, y0, x1, y1 in format_metadata["words"]:
        if w_end <= start or w_start >= end:
            continue
        last = rects[-1] if rects else None
        # Same line when the boxes overlap vertically by more than half: extend the previous rect.
        if last and min(last[3], y1) - max(last[1], y0) > 0.5 * min(last[3] - last[1], y1 - y0) and x0 >= last[0]:
            last[:] = [min(last[0], x0), min(last[1], y0), max(last[2], x1), max(last[3], y1)]
        else:
            rects.append([x0, y0, x1, y1])
    return ImageLocation(regions=[ImageRegion(page=page, rects=rects)], char_start=start, char_end=end)


def label_image(location: dict[str, Any]) -> str:
    pages = sorted({r["page"] for r in location["regions"]})
    return "the image" if pages == [1] else "page " + ", ".join(map(str, pages))
