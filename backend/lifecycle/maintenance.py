"""The daily maintenance job: account purges, idle-document retention, and sweeping data past its use (expired share
links, old usage counters, finished rate-limit windows). Each step is independent and safe to re-run."""

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func

from backend.core.db import system_session
from backend.core.models import SharedLink, Usage
from backend.lifecycle import account, retention
from backend.security import ratelimit

log = logging.getLogger(__name__)


async def sweep_expired(now: datetime) -> dict[str, int]:
    """Expired share links, daily counters older than 40 days, monthly ones older than a year (no one reads them)."""
    day, month = (now - timedelta(days=40)).strftime("%Y-%m-%d"), (now - timedelta(days=366)).strftime("%Y-%m")
    async with system_session() as db:  # service-wide housekeeping: rows of every owner, nothing user-visible
        links = await db.execute(delete(SharedLink).where(SharedLink.expires_at <= now))
        usage = await db.execute(
            delete(Usage).where(
                ((func.length(Usage.period) == 10) & (Usage.period < day))
                | ((func.length(Usage.period) == 7) & (Usage.period < month))
            )
        )
        await db.commit()
    return {"share_links": links.rowcount, "usage_rows": usage.rowcount}  # type: ignore[attr-defined]


async def run_daily(now: datetime | None = None) -> dict[str, int]:
    """All steps; one failing is logged and the others still run. Returns counts (no content) for the log."""
    now = now or datetime.now(UTC)
    out: dict[str, int] = {}
    steps: dict[str, Callable[[], Awaitable[int | dict[str, int]]]] = {
        "accounts_purged": lambda: account.purge_due(now),
        "retention": lambda: retention.sweep(now),
        "expired": lambda: sweep_expired(now),
        "rate_windows": ratelimit.sweep,
    }
    for name, step in steps.items():
        try:
            result = await step()
            out.update({f"{name}.{k}": v for k, v in result.items()} if isinstance(result, dict) else {name: result})
        except Exception:  # noqa: BLE001
            log.exception("maintenance_step_failed", extra={"step": name})
    log.info("maintenance_done", extra=out)
    return out
