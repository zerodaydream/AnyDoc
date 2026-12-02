"""GET /api/plans: what Free and Pro include and what Pro costs, for the plans page. Public: no account data."""

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from backend.billing.plans import limits_of
from backend.core.config import get_settings

router = APIRouter(prefix="/api/plans", tags=["plans"])


class PlansOut(BaseModel):
    enabled: bool  # false = plans are off on this server (local): the page isn't shown
    free: dict[str, Any]
    pro: dict[str, Any]
    pro_price_usd: int  # per year; Pro is sold yearly only
    trial_days: int


@router.get("")
async def plans() -> PlansOut:
    s = get_settings()
    return PlansOut(
        enabled=s.plans_enabled,
        free=asdict(limits_of("free")),
        pro=asdict(limits_of("pro")),
        pro_price_usd=s.pro_price_usd,
        trial_days=s.trial_days,
    )
