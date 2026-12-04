"""The Supabase Auth calls EveryDoc makes server-side: password sign-in for a username and a password-reset email
(public anon key), an invite email and deleting an identity (secret key, server only). Passwords pass through and
are never stored or logged."""

import logging
import uuid
from typing import Any

import httpx

from backend.core.config import get_settings
from backend.core.errors import AppError, Unauthorized

log = logging.getLogger(__name__)
transport: httpx.AsyncBaseTransport | None = None  # tests swap in httpx.MockTransport


class TooManyAttempts(AppError):
    status_code = 429

    def __init__(self) -> None:
        super().__init__("too_many_attempts", "Too many attempts. Wait a few minutes and try again.")


class AuthUnavailable(AppError):
    status_code = 503

    def __init__(self) -> None:
        super().__init__("auth_unavailable", "Sign-in is unavailable right now. Try again shortly.")


class InviteFailed(AppError):
    status_code = 502

    def __init__(self) -> None:
        super().__init__(
            "invite_failed", "The invite email couldn't be sent. The email is on the list; try again later."
        )


def _client(secret: bool = False) -> httpx.AsyncClient:
    s = get_settings()
    headers = {"apikey": s.supabase_anon_key}
    if secret:  # the same key in both headers, as auth-js sends it for admin calls
        headers = {"apikey": s.supabase_secret_key, "Authorization": f"Bearer {s.supabase_secret_key}"}
    return httpx.AsyncClient(
        base_url=f"{s.supabase_url.rstrip('/')}/auth/v1", headers=headers, timeout=10, transport=transport
    )


async def password_sign_in(email: str, password: str) -> dict[str, Any]:
    """Supabase session (access_token, refresh_token, expires_in, ...) or Unauthorized for any bad credential."""
    try:
        async with _client() as c:
            r = await c.post("/token", params={"grant_type": "password"}, json={"email": email, "password": password})
    except httpx.HTTPError:
        raise AuthUnavailable() from None
    if r.status_code == 429:
        raise TooManyAttempts()
    if r.status_code >= 500:
        raise AuthUnavailable()
    if r.status_code != 200:  # wrong password, unconfirmed email, unknown user: one answer for all
        raise Unauthorized("bad_credentials", "Wrong username or password.")
    body: dict[str, Any] = r.json()
    return {k: body[k] for k in ("access_token", "refresh_token", "expires_in", "token_type") if k in body}


async def send_password_reset(email: str) -> None:
    """Ask Supabase to email a reset link back to APP_URL. Failures other than rate limits are swallowed so the
    response never reveals whether the account exists."""
    try:
        async with _client() as c:
            r = await c.post("/recover", params={"redirect_to": get_settings().app_url}, json={"email": email})
    except httpx.HTTPError:
        raise AuthUnavailable() from None
    if r.status_code == 429:
        raise TooManyAttempts()


async def send_invite(email: str) -> bool:
    """Email a Supabase invite whose link returns to APP_URL. True if sent; False if the email already has an
    account (it can simply sign in)."""
    try:
        async with _client(secret=True) as c:
            r = await c.post("/invite", params={"redirect_to": get_settings().app_url}, json={"email": email})
    except httpx.HTTPError:
        raise AuthUnavailable() from None
    if r.status_code == 429:
        raise TooManyAttempts()
    if r.status_code in (400, 422) and any(w in r.text.lower() for w in ("exist", "registered")):
        return False
    if r.status_code >= 300:
        raise InviteFailed()
    return True


async def delete_user(auth_sub: uuid.UUID) -> bool:
    """Hard-delete the sign-in identity (admin API, secret key). True once it is gone, including when it already
    was; False on a failure worth retrying. Without a secret key it can't: logged, and the purge goes on."""
    if not get_settings().supabase_secret_key:
        log.warning("identity_delete_skipped", extra={"reason": "no SUPABASE_SECRET_KEY"})
        return True
    try:
        async with _client(secret=True) as c:
            r = await c.request("DELETE", f"/admin/users/{auth_sub}", json={"should_soft_delete": False})
    except httpx.HTTPError:
        return False
    if r.status_code in (200, 204, 404):
        return True
    log.warning("identity_delete_failed", extra={"status": r.status_code})
    return False
