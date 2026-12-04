"""Run untrusted-file parsing in a child process with a wall-clock timeout and memory cap."""

import multiprocessing as mp
import os
import resource
import sys
import time
from collections.abc import Callable
from multiprocessing.connection import Connection
from typing import Any

from backend.core.errors import InvalidFile, TransientError
from backend.extraction import progress

_ctx = mp.get_context("spawn")
# The cap is on resident memory, checked by the parent. Address space is only a loose backstop: ONNX Runtime and
# BLAS reserve far more than they touch (per CPU thread), so an address-space cap equal to the real need fails them.
_AS_BACKSTOP = 8
_WATCH_S = 0.2
_PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
_TOO_BIG = ("too_complex", "This file needs more memory to read than allowed.")


def _rss_mb(pid: int) -> float | None:
    """Resident memory of a process from /proc (Linux); None where /proc is absent (macOS)."""
    try:
        with open(f"/proc/{pid}/statm") as f:
            return int(f.read().split()[1]) * _PAGE / (1024 * 1024)
    except (OSError, ValueError, IndexError):
        return None


def _child(conn: Connection, mem_mb: int, fn: Callable[..., Any], args: tuple[Any, ...]) -> None:
    try:
        # shortcut: macOS has neither RLIMIT_AS nor /proc; the timeout is the only hard guard there.
        if sys.platform != "darwin":
            limit = mem_mb * _AS_BACKSTOP * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        progress.attach(lambda fraction, label: conn.send(("progress", (fraction, label))))
        conn.send(("ok", fn(*args)))
    except InvalidFile as e:
        conn.send(("invalid", (e.code, e.message)))
    except TransientError as e:  # infrastructure (e.g. a model download), not the file: the job is retried
        conn.send(("transient", str(e)))
    except MemoryError:
        conn.send(("invalid", _TOO_BIG))
    except Exception as e:  # noqa: BLE001 - any parser crash on untrusted input is a file problem
        conn.send(("invalid", ("parse_failed", f"The file couldn't be read ({type(e).__name__}).")))
    finally:
        conn.close()


def run_sandboxed(
    fn: Callable[..., Any],
    *args: Any,
    timeout_s: float,
    mem_mb: int,
    on_progress: Callable[[float, str], None] | None = None,
    check: Callable[[], None] = lambda: None,
) -> Any:
    """Call fn(*args) in a fresh process. fn and its result must be picklable. Progress the child reports (see
    extraction/progress.py) arrives on the same pipe before the result and goes to `on_progress`. `check` runs on
    every poll; whatever it raises kills the child and propagates (a cancel)."""
    parent, child = _ctx.Pipe(duplex=False)
    proc = _ctx.Process(target=_child, args=(child, mem_mb, fn, args), daemon=True)
    proc.start()
    child.close()
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            check()
            left = deadline - time.monotonic()
            if left <= 0:
                raise InvalidFile("parse_timeout", f"Reading this file took longer than {int(timeout_s)} s.")
            ready = parent.poll(min(left, _WATCH_S))
            # shortcut: only the child itself is measured, not programs it starts (ffmpeg, LibreOffice).
            rss = _rss_mb(proc.pid) if proc.pid else None
            if rss is not None and rss > mem_mb:
                raise InvalidFile(*_TOO_BIG)
            if not ready:
                continue
            try:
                kind, payload = parent.recv()
            except EOFError:
                raise InvalidFile("parse_crashed", "The file crashed the reader. It may be damaged.") from None
            if kind != "progress":
                break
            if on_progress:
                on_progress(*payload)
    finally:
        parent.close()
        if proc.is_alive():
            proc.kill()
        proc.join(5)
    if kind == "invalid":
        raise InvalidFile(*payload)
    if kind == "transient":
        raise TransientError(payload)
    return payload
