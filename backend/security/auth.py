"""Auth boundary: every request resolves to a Principal (owner + workspace). Providers swap; callers don't change.

"local": the single local user (development, tests). "supabase": a Supabase Auth JWT, checked against the project's
public keys (JWKS) with no call to Supabase per request (D23). The token comes from the Authorization header, or for
GET/HEAD only from the httpOnly session cookie, which is how <img>, <audio>, <video> and pdf.js load files.
"""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol
from uuid import UUID

import jwt
from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import get_settings
from backend.core.db import system_session, tenant_session
from backend.core.errors import Unauthorized

COOKIE = "everydoc_session"
ALGORITHMS = ["RS256", "ES256"]  # Supabase asymmetric signing keys; the legacy shared-secret HS256 is refused
SAFE_METHODS = {"GET", "HEAD"}  # the cookie is never accepted for a request that changes anything (no CSRF)


@dataclass(frozen=True, slots=True)
class Principal:
    owner_id: UUID
    workspace_id: UUID
    actor: str


class AuthProvider(Protocol):
    async def authenticate(self, request: Request) -> Principal: ...


class LocalSingleUserAuth:
    async def authenticate(self, request: Request) -> Principal:
        s = get_settings()
        return Principal(s.local_owner_id, s.local_workspace_id, "local-user")


@lru_cache(maxsize=1)
def jwks_client() -> jwt.PyJWKClient:
    """The project's public signing keys, cached 5 min and refetched once for an unknown key id."""
    return jwt.PyJWKClient(f"{get_settings().supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json", timeout=10)


def token_from(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header[:7].lower() == "bearer ":
        return header[7:].strip() or None
    if request.method in SAFE_METHODS:
        return request.cookies.get(COOKIE) or None
    return None


def verify(token: str) -> dict[str, Any]:
    """Claims of a valid Supabase access token, else Unauthorized. Blocking (may fetch the JWKS): run in a thread."""
    s = get_settings()
    try:
        if jwt.get_unverified_header(token).get("alg") not in ALGORITHMS:
            raise Unauthorized("bad_token", "Sign in again.")
        key = jwks_client().get_signing_key_from_jwt(token).key
        claims: dict[str, Any] = jwt.decode(
            token,
            key,
            algorithms=ALGORITHMS,
            audience=s.auth_audience,
            issuer=f"{s.supabase_url.rstrip('/')}/auth/v1",
            options={"require": ["exp", "sub", "iss", "aud"]},
            leeway=30,
        )
    except jwt.ExpiredSignatureError:
        raise Unauthorized("token_expired", "Your sign-in expired. Sign in again.") from None
    except (jwt.PyJWTError, ValueError):
        raise Unauthorized("bad_token", "Sign in again.") from None
    if claims.get("role") != "authenticated" or not claims.get("email"):
        raise Unauthorized("bad_token", "Sign in again.")
    return claims


class SupabaseAuth:
    async def authenticate(self, request: Request) -> Principal:
        token = token_from(request)
        if not token:
            raise Unauthorized()
        return await _account(await asyncio.to_thread(verify, token))


async def _account(claims: dict[str, Any]) -> Principal:
    """The account behind verified claims. System scope: the owner isn't known until the lookup ends."""
    from backend.security import accounts

    async with system_session() as db:
        return await accounts.principal_for(db, claims)


async def principal_from_token(token: str | None) -> Principal:
    """For a WebSocket, which can't send headers: the token arrives in its first message, never from the cookie."""
    s = get_settings()
    if s.auth_provider != "supabase":
        return Principal(s.local_owner_id, s.local_workspace_id, "local-user")
    if not token:
        raise Unauthorized()
    return await _account(await asyncio.to_thread(verify, token))


def provider() -> AuthProvider:
    return SupabaseAuth() if get_settings().auth_provider == "supabase" else LocalSingleUserAuth()


async def get_principal(request: Request) -> Principal:
    return await provider().authenticate(request)


async def account_session_dep(p: Principal = Depends(get_principal)) -> AsyncIterator[AsyncSession]:
    """The request's DB session, bound to the caller's owner and workspace: RLS refuses every other row. Also open
    to an account pending deletion: only /api/me, sign-in and restore use it directly."""
    async with tenant_session(p.owner_id, p.workspace_id) as session:
        yield session


async def session_dep(p: Principal = Depends(get_principal)) -> AsyncIterator[AsyncSession]:
    """As account_session_dep, refused (423) while the account is pending deletion."""
    from backend.lifecycle.account import ensure_unlocked

    await ensure_unlocked(p)
    async with tenant_session(p.owner_id, p.workspace_id) as session:
        yield session
