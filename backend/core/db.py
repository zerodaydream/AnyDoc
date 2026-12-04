"""Database engine and sessions. Every transaction runs as the RLS-bound role with its tenant scope (migration 0018).

A session's scope is `info["scope"]`: an (owner_id, workspace_id) pair, or SYSTEM for the few cross-owner paths
(auth, public share tokens, the shared-storage reference check, the worker's first lookup). No scope sees no rows.
"""

import uuid
from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Any, Literal

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Session, SessionTransaction

from backend.core.config import get_settings

APP_ROLE = "everydoc_app"
SYSTEM: Literal["system"] = "system"
Scope = tuple[uuid.UUID, uuid.UUID] | Literal["system"]
# One round trip per transaction; `role` set this way is SET LOCAL ROLE.
_SET_SCOPE = text(
    f"SELECT set_config('role', '{APP_ROLE}', true), set_config('everydoc.scope', :mode, true), "
    "set_config('everydoc.owner_id', :owner, true), set_config('everydoc.workspace_id', :workspace, true)"
)


class Base(DeclarativeBase):
    pass


class ScopedSession(Session):
    """Applies the session's tenant scope at the start of every transaction (SET LOCAL ends with it)."""


@event.listens_for(ScopedSession, "after_begin")
def _apply_scope(session: Session, _: SessionTransaction, connection: Connection) -> None:
    scope: Any = session.info.get("scope")
    mode, owner, workspace = ("system", "", "") if scope == SYSTEM else ("", "", "")
    if isinstance(scope, tuple):
        owner, workspace = str(scope[0]), str(scope[1])
    connection.execute(_SET_SCOPE, {"mode": mode, "owner": owner, "workspace": workspace})


@lru_cache
def get_engine() -> AsyncEngine:
    return create_async_engine(get_settings().database_url, pool_pre_ping=True, pool_size=10)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """Sessions with no scope (they see nothing): use tenant_session or system_session."""
    return async_sessionmaker(get_engine(), expire_on_commit=False, sync_session_class=ScopedSession)


def tenant_session(owner_id: uuid.UUID, workspace_id: uuid.UUID) -> AsyncSession:
    return get_sessionmaker()(info={"scope": (owner_id, workspace_id)})


def system_session() -> AsyncSession:
    """Cross-owner access. Only for paths with no owner yet or that must see all owners; never for user data."""
    return get_sessionmaker()(info={"scope": SYSTEM})


async def system_session_dep() -> AsyncIterator[AsyncSession]:
    async with system_session() as session:
        yield session
