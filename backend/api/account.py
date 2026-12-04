"""Deleting an account (profile danger zone): POST /api/account/delete locks it and schedules its purge after
ACCOUNT_DELETION_GRACE_DAYS; POST /api/account/restore cancels that. Both work while the account is locked."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.lifecycle import account
from backend.security.auth import Principal, account_session_dep, get_principal
from backend.security.ratelimit import per_user

router = APIRouter(prefix="/api/account", tags=["account"], dependencies=[Depends(per_user("account"))])


class DeleteIn(BaseModel):
    confirm: Literal["delete"]  # the word the user typed; anything else is refused (422)


class DeletionOut(BaseModel):
    deletion_scheduled_for: datetime | None


@router.post("/delete")
async def delete_account(
    _: DeleteIn, p: Principal = Depends(get_principal), db: AsyncSession = Depends(account_session_dep)
) -> DeletionOut:
    return DeletionOut(deletion_scheduled_for=await account.request(db, p))


@router.post("/restore")
async def restore_account(
    p: Principal = Depends(get_principal), db: AsyncSession = Depends(account_session_dep)
) -> DeletionOut:
    await account.restore(db, p)
    return DeletionOut(deletion_scheduled_for=None)
