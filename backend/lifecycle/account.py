"""Account deletion with a grace period. Requesting it locks the account at once and emails the restore deadline;
signing in before then can restore it. The daily job then purges it: the sign-in identity first, then every row the
owner holds (any table with owner_id), then each stored file no other account still uses."""

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import get_settings
from backend.core.db import Base, system_session, tenant_session
from backend.core.errors import AppError
from backend.core.models import AccountDeletion, AuditLog, DocumentVersion, Profile, User
from backend.core.purge import key_in_use
from backend.notify import email
from backend.security import supabase
from backend.security.auth import Principal
from backend.storage import get_storage

log = logging.getLogger(__name__)
_TTL_S = 10.0  # another process sees a restore within this long
_locks: dict[uuid.UUID, tuple[float, datetime | None]] = {}


class AccountLocked(AppError):
    """Every route but /api/me, restore and sign-out answers this while deletion is pending."""

    status_code = 423

    def __init__(self, purge_after: datetime) -> None:
        super().__init__("account_pending_deletion", "This account is scheduled for deletion. Restore it to continue.")
        self.extra = {"purge_after": purge_after.isoformat()}


async def locked_until(p: Principal) -> datetime | None:
    """The purge date if the owner asked to delete their account, else None. Cached briefly per process."""
    hit = _locks.get(p.owner_id)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    async with tenant_session(p.owner_id, p.workspace_id) as db:
        when = await db.scalar(select(AccountDeletion.purge_after).where(AccountDeletion.owner_id == p.owner_id))
    _locks[p.owner_id] = (time.monotonic() + _TTL_S, when)
    if len(_locks) > 10_000:
        _locks.clear()
    return when


async def ensure_unlocked(p: Principal) -> None:
    if (when := await locked_until(p)) is not None:
        raise AccountLocked(when)


def _audit(p: Principal, action: str, **details: object) -> AuditLog:
    return AuditLog(
        owner_id=p.owner_id, workspace_id=p.workspace_id, actor=p.actor, action=action, target=str(p.owner_id),
        details=details,
    )  # fmt: skip


async def request(db: AsyncSession, p: Principal) -> datetime:
    """Lock the account and schedule its purge (idempotent: asking again keeps the first date)."""
    row = await db.get(AccountDeletion, p.owner_id)
    if row is None:
        days = get_settings().account_deletion_grace_days
        row = AccountDeletion(
            owner_id=p.owner_id, workspace_id=p.workspace_id, purge_after=datetime.now(UTC) + timedelta(days=days)
        )
        db.add(row)
        db.add(_audit(p, "account.delete_requested", purge_after=row.purge_after.isoformat()))
        await db.commit()
        user = await db.get(User, p.owner_id)
        if user is not None:
            await email.send(
                email.Email(
                    to=user.email,
                    subject="Your EveryDoc account will be deleted",
                    paragraphs=(
                        f"You asked to delete your EveryDoc account. It is locked now and will be deleted for good "
                        f"on {row.purge_after:%-d %B %Y}, with every document, conversation and share link in it.",
                        "Changed your mind? Sign in before then and choose Restore account.",
                        "If you didn't ask for this, sign in now, restore your account and change your password.",
                    ),
                    idempotency_key=f"account-delete-requested/{p.owner_id}/{row.purge_after:%Y%m%d}",
                    action=("Sign in to restore", get_settings().app_url),
                )
            )
    _locks[p.owner_id] = (time.monotonic() + _TTL_S, row.purge_after)
    return row.purge_after


async def restore(db: AsyncSession, p: Principal) -> None:
    """Cancel a pending deletion (idempotent)."""
    result = await db.execute(delete(AccountDeletion).where(AccountDeletion.owner_id == p.owner_id))
    if result.rowcount:  # type: ignore[attr-defined]
        db.add(_audit(p, "account.restored"))
    await db.commit()
    _locks.pop(p.owner_id, None)


async def purge_due(now: datetime) -> int:
    """Purge every account whose grace period has ended. A failure leaves it for the next run."""
    async with system_session() as db:  # every pending account: the job has no owner of its own
        due = (await db.execute(select(AccountDeletion).where(AccountDeletion.purge_after <= now))).scalars().all()
    done = 0
    for row in due:
        try:
            done += await purge(row.owner_id, row.workspace_id, now)
        except Exception:  # noqa: BLE001 - one account failing must not stop the others
            log.exception("account_purge_failed", extra={"owner_id": str(row.owner_id)})
    return done


async def purge(owner: uuid.UUID, ws: uuid.UUID, now: datetime) -> int:
    """Delete the account for good. 1 if purged; 0 if it was restored meanwhile or the identity couldn't go yet."""
    async with system_session() as db:
        user = await db.get(User, owner)
    if (
        user is not None
        and get_settings().auth_provider == "supabase"
        and not await supabase.delete_user(user.auth_sub)
    ):
        return 0  # the identity must go first, or it could sign in to a fresh account: retry tomorrow

    async with tenant_session(owner, ws) as db:
        pending = await db.scalar(
            select(AccountDeletion.purge_after).where(AccountDeletion.owner_id == owner).with_for_update()
        )
        if pending is None or pending > now:
            return 0
        rows = (await db.execute(select(DocumentVersion.storage_key, DocumentVersion.meta))).all()
        keys = {k for k, _ in rows} | {
            k for _, meta in rows for k in ((meta or {}).get("renditions") or {}).values() if isinstance(k, str)
        }
        if avatar := await db.scalar(select(Profile.avatar_key)):
            keys.add(avatar)
        documents = await db.scalar(text("SELECT count(*) FROM documents"))  # RLS: this owner's only
        # Children before parents. Every owner-held table is covered, so a new table can't be forgotten.
        for table in reversed(Base.metadata.sorted_tables):
            if "owner_id" in table.c:
                await db.execute(table.delete().where(table.c.owner_id == owner))
            elif table.name == "users":
                await db.execute(table.delete().where(table.c.id == owner))
        p = Principal(owner, ws, "system:account-deletion")
        db.add(_audit(p, "account.purged", documents=documents or 0))  # ids and counts only
        await db.commit()

    for key in keys:  # after the rows, so a failure leaves an orphan file, never a row without its file
        if not await key_in_use(key):
            try:
                await get_storage().delete(key)
            except Exception:  # noqa: BLE001
                log.warning("stored_file_delete_failed", extra={"owner_id": str(owner)})
    if user is not None:
        from backend.security import accounts

        accounts.forget(str(user.auth_sub))
        await email.send(
            email.Email(
                to=user.email,
                subject="Your EveryDoc account has been deleted",
                paragraphs=(
                    "Your EveryDoc account and everything in it have been deleted, as you asked.",
                    "Thank you for trying EveryDoc. You're welcome back any time.",
                ),
                idempotency_key=f"account-deleted/{owner}",
            )
        )
    _locks.pop(owner, None)
    return 1
