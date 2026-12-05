"""EveryDoc accounts behind Supabase identities: first sign-in creates the user and its personal workspace (invite
permitting), usernames are unique and lower-case, and resolved principals are cached briefly in memory."""

import re
import time
import uuid
from collections import OrderedDict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.billing.plans import start_trial
from backend.core.config import get_settings
from backend.core.errors import AppError, Conflict, Forbidden
from backend.core.models import Invite, User, Workspace
from backend.security.auth import Principal

USERNAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,29}$")
RESERVED = {"admin", "administrator", "root", "support", "help", "everydoc", "system", "api", "me", "null"}
_TTL_S = 60.0
_MAX = 10_000
_cache: "OrderedDict[str, tuple[float, Principal]]" = OrderedDict()


class BadUsername(AppError):
    status_code = 422


def normalise_username(raw: str) -> str:
    """Lower-case username, or BadUsername with the rule it breaks."""
    name = raw.strip().lower()
    if not USERNAME.match(name):
        raise BadUsername(
            "bad_username", "Use 3–30 letters, digits, dots, dashes or underscores, starting with a letter or digit."
        )
    if name in RESERVED:
        raise BadUsername("bad_username", "That username is reserved.")
    return name


def forget(sub: str | None = None) -> None:
    """Drop cached principals (one user, or all): after a username change, or in tests."""
    if sub is None:
        _cache.clear()
    else:
        _cache.pop(sub, None)


async def on_invite_list(db: AsyncSession, email: str) -> bool:
    return await db.scalar(select(Invite.email).where(Invite.email == email)) is not None


async def invited(db: AsyncSession, email: str) -> bool:
    """Whether this email may create an account: anyone while sign-up is open, else only the invite list."""
    return get_settings().auth_signup_open or await on_invite_list(db, email)


async def username_free(db: AsyncSession, name: str) -> bool:
    return await db.scalar(select(User.id).where(User.username == name)) is None


async def email_for(db: AsyncSession, username: str) -> str | None:
    return await db.scalar(select(User.email).where(User.username == username.strip().lower()))


async def principal_for(db: AsyncSession, claims: dict[str, Any]) -> Principal:
    """The verified identity's owner + workspace, creating both on first sign-in if the email is invited."""
    sub = str(claims["sub"])
    hit = _cache.get(sub)
    if hit and hit[0] > time.monotonic():
        _cache.move_to_end(sub)
        return hit[1]
    user = await _known(db, uuid.UUID(sub), str(claims["email"]).lower())
    if user is None:
        user = await _first_sign_in(db, uuid.UUID(sub), str(claims["email"]).lower(), claims.get("user_metadata") or {})
    p = Principal(user.id, user.workspace_id, f"user:{user.id}")
    _cache[sub] = (time.monotonic() + _TTL_S, p)
    if len(_cache) > _MAX:
        _cache.popitem(last=False)
    return p


async def _known(db: AsyncSession, sub: uuid.UUID, email: str) -> User | None:
    """The account for this identity. A verified email seen under a new provider id (the identity was deleted and
    recreated) is the same person: re-link it so their documents stay theirs. Supabase only issues sessions for
    confirmed emails ("Confirm email" on, D23), which is what makes the email trustworthy here."""
    user = await db.scalar(select(User).where(User.auth_sub == sub))
    if user is not None:
        return user
    user = await db.scalar(select(User).where(User.email == email))
    if user is not None:
        user.auth_sub = sub
        await db.commit()
    return user


async def _first_sign_in(db: AsyncSession, sub: uuid.UUID, email: str, meta: dict[str, Any]) -> User:
    if not await invited(db, email):
        raise Forbidden("not_invited", "EveryDoc is invite-only for now. This email isn't on the list yet.")
    username = None
    try:  # the username picked at sign-up travels in user_metadata; kept only if valid and still free
        wanted = normalise_username(str(meta.get("username") or ""))
        username = wanted if await username_free(db, wanted) else None
    except BadUsername:
        pass
    ws = Workspace(id=uuid.uuid4(), owner_id=sub, name="Personal")
    user = User(id=sub, auth_sub=sub, email=email, username=username, workspace_id=ws.id)
    db.add(ws)
    await db.flush()
    db.add(user)
    if await on_invite_list(db, email):  # the Pro trial is for invited people only, even when sign-up is open
        await start_trial(db, sub)
    try:
        await db.commit()
    except IntegrityError:  # a parallel first request won, or the username was just taken
        await db.rollback()
        existing = await _known(db, sub, email)
        if existing is None:
            raise Conflict("account_conflict", "This account couldn't be set up. Try signing in again.") from None
        return existing
    return user


async def set_username(db: AsyncSession, user_id: uuid.UUID, raw: str) -> str:
    name = normalise_username(raw)
    user = await db.get(User, user_id)
    if user is None:
        raise Forbidden("forbidden", "Not allowed.")
    if user.username == name:
        return name
    taken = await db.scalar(select(func.count()).select_from(User).where(User.username == name, User.id != user_id))
    if taken:
        raise Conflict("username_taken", "That username is taken.")
    user.username = name
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise Conflict("username_taken", "That username is taken.") from None
    return name
