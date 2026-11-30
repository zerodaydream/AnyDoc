"""Progress from inside the parsing sandbox. Formats call `report`; the sandbox forwards it to the pipeline, which
shows it on the document ("Reading page 12 of 40"). Outside a sandbox (tests, in-process runs) it does nothing."""

import time
from collections.abc import Callable

Sink = Callable[[float, str], None]
MIN_INTERVAL_S = 0.3  # at most ~3 updates a second; the last step (fraction 1) always goes through

_sink: Sink | None = None
_last = 0.0


def attach(sink: Sink | None) -> None:
    """Called by the sandbox child before running the extractor."""
    global _sink, _last
    _sink, _last = sink, 0.0


def report(fraction: float, label: str) -> None:
    """How far extraction is (0..1) and what it is doing, in words people read."""
    global _last
    if _sink is None:
        return
    now = time.monotonic()
    if fraction < 1 and now - _last < MIN_INTERVAL_S:
        return
    _last = now
    _sink(min(1.0, max(0.0, fraction)), label[:120])
