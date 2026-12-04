"""App rate limits: fixed windows counted in Postgres, so every API process and server shares one count.

Limits are named in RATE_LIMITS ("20/m"). Routes take `Depends(per_user(name))` (the signed-in owner) or
`Depends(per_ip(name))` (the visitor). Keys are hashed before they are stored, in an UNLOGGED table swept daily."""

import hashlib
import math
import time
from collections.abc import Awaitable, Callable

from fastapi import Depends, Request
from sqlalchemy import text

from backend.core.config import get_settings
from backend.core.db import get_engine
from backend.core.errors import RateLimited
from backend.security.auth import Principal, get_principal

_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
# The login role runs this, outside any request transaction: a request that later fails still counts.
_HIT = text(
    "INSERT INTO rate_limits (key, window_start, hits) VALUES (:k, :w, 1) "
    "ON CONFLICT (key, window_start) DO UPDATE SET hits = rate_limits.hits + 1 RETURNING hits"
)


def parse(spec: str) -> tuple[int, int]:
    """ "20/m" -> (20, 60). Specs are validated when settings load."""
    count, unit = spec.split("/")
    return int(count), _UNITS[unit]


def client_ip(request: Request) -> str:
    """The visitor's IP: from the header our own proxy overwrites (CLIENT_IP_HEADER), else the socket peer."""
    header = get_settings().client_ip_header
    if header and (value := request.headers.get(header, "").split(",")[0].strip()):
        return value
    return request.client.host if request.client else "unknown"


async def hit(key: str, limit: int, window_s: int) -> None:
    """Count one request for `key`; RateLimited (with the seconds left in the window) past `limit`."""
    now = time.time()
    start = int(now // window_s * window_s)
    digest = hashlib.sha256(key.encode()).digest()[:16]  # no owner id or IP is stored
    async with get_engine().begin() as c:
        hits = (await c.execute(_HIT, {"k": digest, "w": start})).scalar_one()
    if hits > limit:
        raise RateLimited(max(1, math.ceil(start + window_s - now)))


async def check(name: str, subject: str) -> None:
    limit, window = parse(get_settings().rate_limits[name])
    await hit(f"{name}:{subject}", limit, window)


def per_user(name: str) -> Callable[..., Awaitable[None]]:
    """Dependency: RATE_LIMITS[name] per signed-in owner."""

    async def limit(p: Principal = Depends(get_principal)) -> None:
        await check(name, str(p.owner_id))

    return limit


def per_ip(name: str) -> Callable[..., Awaitable[None]]:
    """Dependency: RATE_LIMITS[name] per visitor IP."""

    async def limit(request: Request) -> None:
        await check(name, client_ip(request))

    return limit


async def sweep(older_than_s: int = 2 * 86400) -> int:
    """Delete finished windows (the longest limit is a day). Run daily by the maintenance job."""
    async with get_engine().begin() as c:
        r = await c.execute(
            text("DELETE FROM rate_limits WHERE window_start < :t"), {"t": int(time.time()) - older_than_s}
        )
    return int(r.rowcount)


async def reset() -> None:
    """Forget every count (tests)."""
    async with get_engine().begin() as c:
        await c.execute(text("TRUNCATE rate_limits"))
