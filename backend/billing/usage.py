"""Usage counters behind plan quotas. A take is one atomic upsert that only succeeds under the limit, so parallel
requests can't overshoot; work that fails gives its take back. Days and months are UTC."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.models import Usage

Span = Literal["day", "month", "life"]


def period(span: Span, at: datetime | None = None) -> str:
    at = (at or datetime.now(UTC)).astimezone(UTC)
    return {"day": at.strftime("%Y-%m-%d"), "month": at.strftime("%Y-%m"), "life": "life"}[span]


def resets_at(span: Span, at: datetime | None = None) -> datetime | None:
    """When the current period ends (None for lifetime counters)."""
    at = (at or datetime.now(UTC)).astimezone(UTC)
    if span == "day":
        return datetime(at.year, at.month, at.day, tzinfo=UTC) + timedelta(days=1)
    if span == "month":
        return datetime(at.year + at.month // 12, at.month % 12 + 1, 1, tzinfo=UTC)
    return None


async def used(db: AsyncSession, owner_id: uuid.UUID, metric: str, span: Span) -> int:
    n = await db.scalar(
        select(Usage.used).where(Usage.owner_id == owner_id, Usage.metric == metric, Usage.period == period(span))
    )
    return n or 0


async def take(db: AsyncSession, owner_id: uuid.UUID, metric: str, span: Span, limit: int | None, n: int = 1) -> bool:
    """Add n to this period's counter if it stays within limit (None = no limit, still counted). Commits."""
    if limit is not None and n > limit:
        return False
    stmt = (
        insert(Usage)
        .values(owner_id=owner_id, metric=metric, period=period(span), used=n)
        .on_conflict_do_update(
            index_elements=[Usage.owner_id, Usage.metric, Usage.period],
            set_={"used": Usage.used + n},
            where=None if limit is None else (Usage.used + n <= limit),
        )
        .returning(Usage.used)
    )
    got = await db.scalar(stmt)
    await db.commit()
    return got is not None


async def give_back(db: AsyncSession, owner_id: uuid.UUID, metric: str, period_key: str, n: int = 1) -> None:
    """Undo a take in the period it was made (failed processing, failed answer). Never below zero. Commits."""
    await db.execute(
        update(Usage)
        .where(Usage.owner_id == owner_id, Usage.metric == metric, Usage.period == period_key, Usage.used >= n)
        .values(used=Usage.used - n)
    )
    await db.commit()
