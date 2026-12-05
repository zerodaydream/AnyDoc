"""Plan checks at the points where work starts: upload, new conversation, question, web search, media extraction.
Each refuses before anything costly runs and records what it took so a failure can give it back."""

import math
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.billing import usage
from backend.billing.plans import PlanState, ProRequired, QuotaExceeded
from backend.core.config import clamp_level, get_settings
from backend.core.models import ChatSession, DocumentVersion

MEDIA = {"audio", "video"}
Taken = dict[str, str]  # metric -> period it was taken in


def _upgrade(state: PlanState) -> bool:
    """Whether hitting a limit should offer the upgrade: on Free and during the trial, not on paid Pro."""
    return state.plan != "pro" or state.status == "trialing"


def _quota(state: PlanState, metric: str, limit: int, span: usage.Span, message: str, used: int | None = None) -> None:
    raise QuotaExceeded(
        metric, limit, limit if used is None else used, usage.resets_at(span), message, upgrade=_upgrade(state)
    )


async def _take(
    db: AsyncSession,
    owner: uuid.UUID,
    state: PlanState,
    metric: str,
    span: usage.Span,
    limit: int | None,
    message: str,
    taken: Taken,
) -> None:
    if not await usage.take(db, owner, metric, span, limit):
        await give_back_all(db, owner, taken)  # all or nothing: earlier takes of this request are undone
        _quota(state, metric, limit or 0, span, message)
    taken[metric] = usage.period(span)


async def give_back_all(db: AsyncSession, owner: uuid.UUID, taken: Taken) -> None:
    for metric, period_key in taken.items():
        await usage.give_back(db, owner, metric, period_key)


async def upload(db: AsyncSession, owner: uuid.UUID, state: PlanState, fmt: str, size: int) -> Taken:
    """Format, size, storage and monthly-upload checks for a new file; `size` is the declared Content-Length."""
    lim = state.limits
    taken: Taken = {}
    if lim.max_file_mb is not None and fmt not in MEDIA and size > lim.max_file_mb * 2**20:  # media: length caps
        raise ProRequired(f"Your plan takes files up to {lim.max_file_mb} MB. Pro takes larger files.")
    if lim.storage_mb is not None:
        stored = await db.scalar(
            select(func.coalesce(func.sum(DocumentVersion.size_bytes), 0)).where(DocumentVersion.owner_id == owner)
        )
        if int(stored or 0) + size > lim.storage_mb * 2**20:
            raise QuotaExceeded(
                "storage_mb",
                lim.storage_mb,
                int(stored or 0) // 2**20,
                None,
                f"Your files use your {lim.storage_mb} MB of storage. Delete some, or upgrade for more.",
                upgrade=_upgrade(state),
            )
    if fmt in MEDIA and not lim.media:
        if lim.taste_files <= 0:
            raise ProRequired("Audio and video need Pro.")
        await _take(
            db,
            owner,
            state,
            "media_taste",
            "life",
            lim.taste_files,
            f"You've used your free try of audio and video ({lim.taste_files} file). Pro opens them fully.",
            taken,
        )
    await _take(
        db,
        owner,
        state,
        "uploads",
        "month",
        lim.uploads_per_month,
        f"You've uploaded {lim.uploads_per_month} files this month, your plan's limit.",
        taken,
    )
    return taken


async def new_session(db: AsyncSession, owner: uuid.UUID, state: PlanState) -> None:
    cap = state.limits.active_sessions
    if cap is None:
        return
    n = await db.scalar(select(func.count()).select_from(ChatSession).where(ChatSession.owner_id == owner)) or 0
    if n >= cap:
        raise QuotaExceeded(
            "active_sessions",
            cap,
            n,
            None,
            f"Your plan keeps {cap} conversations. Delete one to start another, or upgrade.",
            upgrade=_upgrade(state),
        )


def pick(state: PlanState, model: str | None, thinking: str | None) -> tuple[str, str | None]:
    """The model and thinking level this plan lets the question use. An explicit choice the plan doesn't allow is
    refused; a configured default it doesn't allow is lowered to what it does."""
    s = get_settings()
    lim = state.limits
    chosen = model or s.default_model
    if chosen in lim.excluded_models:
        if model is not None:
            raise ProRequired("This model isn't part of the trial. Upgrade to Pro to use it.")
        options = [s.fast_model_for(chosen), *s.allowed_models]
        chosen = next((m for m in options if m not in lim.excluded_models), chosen)
    if lim.free_models_only and s.free_models and chosen not in s.free_models:
        if model is not None:
            raise ProRequired("This model needs Pro.")
        fast = s.fast_model_for(chosen)
        chosen = fast if fast in s.free_models else s.free_models[0]
    levels, default = s.thinking_for(chosen)
    level = (thinking or default).lower()
    if lim.thinking is not None and level not in lim.thinking:
        if thinking is not None:
            raise ProRequired(f"Thinking level {level!r} needs Pro.")
        ok = [lv for lv in levels if lv in lim.thinking]
        level = clamp_level(level, ok) if ok else "off"
    return chosen, level


async def question(db: AsyncSession, owner: uuid.UUID, state: PlanState, model: str) -> Taken:
    lim = state.limits
    taken: Taken = {}
    if lim.trial_questions is not None:
        await _take(
            db,
            owner,
            state,
            "trial_questions",
            "life",
            lim.trial_questions,
            f"You've used the {lim.trial_questions} questions in your trial. Upgrade to Pro to keep asking.",
            taken,
        )
    if model in get_settings().large_models:
        await _take(
            db,
            owner,
            state,
            "large_questions",
            "month",
            lim.large_questions_per_month,
            f"You've used this month's {lim.large_questions_per_month} questions on large models. "
            "Pick a standard model.",
            taken,
        )
    await _take(
        db,
        owner,
        state,
        "questions_day",
        "day",
        lim.questions_per_day,
        f"You've asked {lim.questions_per_day} questions today, your plan's daily limit.",
        taken,
    )
    await _take(
        db,
        owner,
        state,
        "questions_month",
        "month",
        lim.questions_per_month,
        f"You've asked {lim.questions_per_month} questions this month, your plan's limit.",
        taken,
    )
    return taken


async def web_search(db: AsyncSession, owner: uuid.UUID, state: PlanState) -> bool:
    """Whether this answer may search the web; counts it if so."""
    return await usage.take(db, owner, "web_searches", "day", state.limits.web_searches_per_day)


async def media_minutes_left(db: AsyncSession, owner: uuid.UUID, state: PlanState, taken: Taken) -> int | None:
    """Longest recording this owner may process now, in minutes (None = only the format's own cap). `taken` is
    what the upload took: the free try allows its own length."""
    lim = state.limits
    if taken.get("media_taste"):
        return lim.taste_minutes
    if lim.media_minutes_per_month is None:
        return None
    return max(0, lim.media_minutes_per_month - await usage.used(db, owner, "media_minutes", "month"))


async def media_used(db: AsyncSession, owner: uuid.UUID, state: PlanState, taken: Taken, duration_ms: int) -> None:
    """Count a processed recording's minutes (rounded up) against the month. The free try is not counted."""
    if taken.get("media_taste") or state.limits.media_minutes_per_month is None:
        return
    await usage.take(db, owner, "media_minutes", "month", None, math.ceil(duration_ms / 60_000))


_SPANS: dict[str, usage.Span] = {
    "questions_day": "day",
    "questions_month": "month",
    "large_questions": "month",
    "web_searches": "day",
    "uploads": "month",
    "media_minutes": "month",
    "media_taste": "life",
    "trial_questions": "life",
}


async def snapshot(db: AsyncSession, owner: uuid.UUID) -> dict[str, int]:
    """This period's use of every metered limit, for the account's usage meter."""
    counts = {m: await usage.used(db, owner, m, span) for m, span in _SPANS.items()}
    counts["active_sessions"] = (
        await db.scalar(select(func.count()).select_from(ChatSession).where(ChatSession.owner_id == owner)) or 0
    )
    stored = await db.scalar(
        select(func.coalesce(func.sum(DocumentVersion.size_bytes), 0)).where(DocumentVersion.owner_id == owner)
    )
    counts["storage_mb"] = int(stored or 0) // 2**20
    return counts
