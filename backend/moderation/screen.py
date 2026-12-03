"""The screening step: refuse a file when any sampled picture scores at or above MODERATION_THRESHOLD.
Logs and traces carry only the verdict and the top score, never the pictures."""

import asyncio
import logging

from backend.core.config import get_settings
from backend.core.errors import InvalidFile
from backend.moderation import classifier
from backend.moderation.samples import spread
from backend.observability.tracing import trace_metadata

log = logging.getLogger(__name__)
BLOCKED = "content_blocked"
MESSAGE = "This file can’t be uploaded because it appears to contain content that isn’t allowed on EveryDoc."


async def screen(pictures: list[bytes]) -> None:
    """Raise InvalidFile(content_blocked) when a picture is over the threshold. No pictures, or screening off: pass."""
    s = get_settings()
    if not s.moderation_enabled or not pictures:
        return
    chosen = spread(pictures, s.moderation_max_pictures)
    top = max(await asyncio.to_thread(classifier.scores, chosen), default=0.0)
    blocked = top >= s.moderation_threshold
    trace_metadata(moderation="blocked" if blocked else "clean", moderation_top=round(top, 3), pictures=len(chosen))
    if blocked:
        log.info("upload_blocked", extra={"pictures": len(chosen), "top": round(top, 3)})
        raise InvalidFile(BLOCKED, MESSAGE)
