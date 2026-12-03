"""Help page content: what each enabled format is and how EveryDoc reads it. Text lives in backend/help.json (its own
config, edited without code); formats turned off in ENABLED_FEATURES drop out, and every limit it names is a
placeholder filled from the running settings (config.json), so changing a limit there changes the page."""

import functools
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from backend.core.config import get_settings
from backend.extraction.registry import enabled_handlers, upload_limit_mb

HELP_JSON = Path(__file__).resolve().parents[1] / "help.json"
router = APIRouter(prefix="/api/help", tags=["help"])


class FormatHelp(BaseModel):
    name: str
    label: str
    title: str  # the help page's heading for it (help.json "title", else the label)
    extensions: list[str]
    max_mb: int
    limit: str  # the badge beside the title, e.g. "Up to 500 MB and 60 minutes"
    summary: str = ""
    how: list[str] = []
    ask: list[str] = []
    notes: list[str] = []


class HelpOut(BaseModel):
    title: str
    intro: str
    notes: list[str]
    formats: list[FormatHelp]


@functools.cache
def _content() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(HELP_JSON.read_text(encoding="utf-8"))
    return data


LIMITS = ("max_upload_mb", "max_video_mb", "max_pages", "max_audio_minutes", "max_video_minutes")


def _filler(max_mb: int) -> Callable[[str], str]:
    """Fills "{max_audio_minutes}" and the like from the running settings; {max_mb} is the format's own upload cap."""
    s = get_settings()
    values = {**{k: getattr(s, k) for k in LIMITS}, "max_mb": max_mb}
    return lambda text: text.format_map(values)


@router.get("")
async def help_content() -> HelpOut:
    """The help page, for the formats this server accepts now (same order as the upload list)."""
    c = _content()
    entries = c.get("formats", {})
    formats = []
    for h in enabled_handlers():
        e = entries.get(h.name, {})
        cap = upload_limit_mb(h)
        fill = _filler(cap)
        formats.append(
            FormatHelp(
                name=h.name,
                label=h.label,
                title=e.get("title") or h.label,
                extensions=list(h.extensions),
                max_mb=cap,
                limit=fill(e.get("limit") or c["limit"]),
                summary=fill(e.get("summary", "")),
                how=[fill(x) for x in e.get("how", [])],
                ask=[fill(x) for x in e.get("ask", [])],
                notes=[fill(x) for x in e.get("notes", [])],
            )
        )
    general = _filler(get_settings().max_upload_mb)
    return HelpOut(title=c["title"], intro=c["intro"], notes=[general(x) for x in c.get("notes", [])], formats=formats)
