"""Plans and what each allows (docs/SUBSCRIPTION.md). Limits live here and in config.json's PLAN_LIMITS, never as
scattered plan checks; None means unlimited. With PLANS_ENABLED off everyone gets the unlimited "local" plan."""

import uuid
from dataclasses import dataclass, field, fields, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import get_settings
from backend.core.errors import AppError
from backend.core.models import Subscription

PAID = {"trialing", "active", "past_due"}  # past_due keeps Pro while the provider retries the payment


@dataclass(frozen=True)
class Limits:
    max_file_mb: int | None = None
    max_pages: int | None = None
    uploads_per_month: int | None = None
    storage_mb: int | None = None
    active_sessions: int | None = None
    questions_per_day: int | None = None
    questions_per_month: int | None = None
    large_questions_per_month: int | None = None
    web_searches_per_day: int | None = None
    thinking: tuple[str, ...] | None = None  # allowed levels incl. "off"; None = all
    media: bool = True  # audio and video
    media_minutes_per_month: int | None = None
    taste_files: int = 0  # without media: audio/video files allowed per account, for a first try
    taste_minutes: int = 0
    vision: bool = True
    free_models_only: bool = False
    share_document: bool = True  # share links that include the whole document (viewer + download)
    ask_selection: bool = True  # asking about a region the reader selected in the viewer
    trial_questions: int | None = None  # questions for the whole trial (a lifetime counter); None = no such cap
    excluded_models: tuple[str, ...] = ()  # models this plan may not use (ids from config.json only)


DEFAULTS: dict[str, Limits] = {
    "free": Limits(
        max_file_mb=20,
        max_pages=100,
        uploads_per_month=5,
        storage_mb=500,
        active_sessions=5,
        questions_per_day=15,
        large_questions_per_month=0,
        web_searches_per_day=5,
        thinking=("off", "minimal", "low"),
        media=False,
        media_minutes_per_month=0,
        taste_files=1,
        taste_minutes=10,
        vision=False,
        free_models_only=True,
        share_document=False,
        ask_selection=False,
    ),
    "pro": Limits(
        max_file_mb=100,
        max_pages=500,
        uploads_per_month=300,
        storage_mb=20_480,
        questions_per_day=100,
        questions_per_month=2000,
        large_questions_per_month=150,
        web_searches_per_day=200,
        media_minutes_per_month=600,
    ),
    "local": Limits(),
}


def limits_of(plan: str) -> Limits:
    """The plan's limits: the defaults above with config.json's PLAN_LIMITS[plan] laid over them. "trial" is Pro
    with PLAN_LIMITS["trial"] laid over it."""
    base = limits_of("pro") if plan == "trial" else DEFAULTS[plan]
    known = {f.name for f in fields(Limits)}
    override: dict[str, Any] = {k: v for k, v in get_settings().plan_limits.get(plan, {}).items() if k in known}
    for key in ("thinking", "excluded_models"):
        if isinstance(override.get(key), list):
            override[key] = tuple(override[key])
    return replace(base, **override)


@dataclass(frozen=True)
class PlanState:
    plan: str  # free | pro | local
    status: str  # free | trialing | active | past_due | canceled | local
    period_end: datetime | None = None
    limits: Limits = field(default_factory=Limits)


async def plan_for(db: AsyncSession, owner_id: uuid.UUID) -> PlanState:
    """The owner's plan right now. A subscription past its period end is Free again: nothing is deleted."""
    if not get_settings().plans_enabled:
        return PlanState("local", "local", None, limits_of("local"))
    sub = await db.get(Subscription, owner_id)
    if sub is not None and sub.status in PAID and sub.current_period_end > datetime.now(UTC):
        limits = limits_of("trial" if sub.status == "trialing" else sub.plan)
        return PlanState(sub.plan, sub.status, sub.current_period_end, limits)
    return PlanState("free", "free", None, limits_of("free"))


async def start_trial(db: AsyncSession, owner_id: uuid.UUID) -> None:
    """Pro for TRIAL_DAYS on a new account, no card. Added to the caller's transaction."""
    days = get_settings().trial_days
    if days > 0 and await db.get(Subscription, owner_id) is None:
        end = datetime.now(UTC) + timedelta(days=days)
        db.add(Subscription(owner_id=owner_id, plan="pro", status="trialing", current_period_end=end))


class ProRequired(AppError):
    status_code = 403

    def __init__(self, message: str) -> None:
        super().__init__("pro_required", message)
        self.extra = {"upgrade": True}


class QuotaExceeded(AppError):
    """A plan limit was reached: 429 with what was hit, how much and when it resets."""

    status_code = 429

    def __init__(
        self, metric: str, limit: int, used: int, resets_at: datetime | None, message: str, upgrade: bool = True
    ) -> None:
        super().__init__("quota_exceeded", message)
        self.extra = {
            "metric": metric,
            "limit": limit,
            "used": used,
            "resets_at": resets_at.isoformat() if resets_at else None,
            "upgrade": upgrade,
        }
