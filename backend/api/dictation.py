"""Live dictation over a WebSocket (transcription/live.py).

Client: {"token": "..."} first, then binary frames of 16 kHz mono little-endian int16 PCM, then {"type": "stop"};
closing the socket cancels. Server: {"type": "text", "text"} each time the text so far changes, {"type": "final",
"text"} after stop, or {"type": "error", "message"} before closing. Transcripts are never logged.
"""

import asyncio
import json
import logging
import time
from contextlib import suppress
from uuid import UUID

import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.core.config import get_settings
from backend.core.errors import AppError, Unauthorized
from backend.lifecycle.account import ensure_unlocked
from backend.security import ratelimit
from backend.security.auth import principal_from_token
from backend.transcription.live import LiveDictation

log = logging.getLogger(__name__)
router = APIRouter()
DRAFT_EVERY_S = 0.3
_open: set[UUID] = set()  # owners with a dictation open in this process: one each


async def _fail(ws: WebSocket, message: str, code: int) -> None:
    with suppress(Exception):
        await ws.send_json({"type": "error", "message": message})
        await ws.close(code)


async def _pump(ws: WebSocket, live: LiveDictation, stop: asyncio.Event) -> None:
    """Send the text so far as it changes, until `stop`. Finishes its current decode instead of being cancelled."""
    while not stop.is_set():
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), DRAFT_EVERY_S)
        if not stop.is_set() and (text := await live.update()) is not None:
            await ws.send_json({"type": "text", "text": text})


@router.websocket("/api/dictation")
async def dictation(ws: WebSocket) -> None:
    await ws.accept()
    s = get_settings()
    try:
        first = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
        principal = await principal_from_token(first.get("token") if isinstance(first, dict) else None)
    except (TimeoutError, Unauthorized, ValueError, KeyError, WebSocketDisconnect):
        await _fail(ws, "Sign in again to use dictation.", 1008)
        return
    if not s.dictation_enabled:
        await _fail(ws, "Dictation is turned off on this server.", 1008)
        return
    try:
        await ensure_unlocked(principal)
        await ratelimit.check("dictation", str(principal.owner_id))
    except AppError as e:
        await _fail(ws, e.message, 1008)
        return
    owner = principal.owner_id
    if owner in _open or len(_open) >= s.dictation_max_sessions:
        await _fail(ws, "Dictation is busy right now. Try again in a moment.", 1013)
        return
    _open.add(owner)
    started, outcome = time.perf_counter(), "cancelled"
    live = LiveDictation(s.dictation_max_s)
    stop = asyncio.Event()
    pump = asyncio.create_task(_pump(ws, live, stop))
    try:
        while not live.full and not pump.done():
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if (data := msg.get("bytes")) is not None:
                live.feed(np.frombuffer(data[: len(data) // 2 * 2], "<i2").astype(np.float32) / np.float32(32768))
            elif json.loads(msg.get("text") or "{}").get("type") == "stop":
                break
        stop.set()
        await pump  # re-raises a send failure: the client has gone
        await ws.send_json({"type": "final", "text": await live.finish()})
        outcome = "finished"
        await ws.close()
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass  # the client went away or sent garbage: nothing to answer
    except Exception:
        log.exception("dictation_failed")
        await _fail(ws, "Dictation failed. Try again.", 1011)
    finally:
        stop.set()
        pump.cancel()
        with suppress(BaseException):
            await pump
        _open.discard(owner)
        log.info(
            "dictation",
            extra={
                "outcome": outcome,
                "audio_s": round(live.n / 16000, 1),
                "ms": int((time.perf_counter() - started) * 1000),
            },
        )
