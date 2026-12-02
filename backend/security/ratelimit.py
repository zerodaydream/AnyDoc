"""Basic per-process rate limits for public endpoints: fixed windows keyed by visitor and route.

Counts live in memory, so each server process limits on its own; a shared store (Redis) would make it global."""

import time

from backend.core.errors import RateLimited

_MAX_KEYS = 50_000
_windows: dict[str, tuple[float, int]] = {}  # key -> (window start, count)


def hit(key: str, limit: int, window_s: float) -> None:
    """Counts one request for `key`; raises RateLimited past `limit` within `window_s` seconds."""
    now = time.monotonic()
    if len(_windows) > _MAX_KEYS:  # drop finished windows so the table stays small
        for k in [k for k, (start, _) in _windows.items() if now - start > 3600]:
            del _windows[k]
    start, count = _windows.get(key, (now, 0))
    if now - start >= window_s:
        start, count = now, 0
    if count >= limit:
        raise RateLimited()
    _windows[key] = (start, count + 1)


def reset() -> None:
    """Forget every count (tests)."""
    _windows.clear()
