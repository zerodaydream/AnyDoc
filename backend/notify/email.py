"""Transactional email through Resend's HTTP API (no SDK). Off without RESEND_API_KEY: skips, and logs only that.

Every message carries an idempotency key, so a retried job never sends it twice within Resend's 24 hours.
Message text is never logged."""

import html
import logging
from dataclasses import dataclass

import httpx

from backend.core.config import get_settings

log = logging.getLogger(__name__)
transport: httpx.AsyncBaseTransport | None = None  # tests swap in httpx.MockTransport
RESEND_URL = "https://api.resend.com/emails"


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    paragraphs: tuple[str, ...]  # plain text; the HTML version is built from these, escaped
    idempotency_key: str  # "<kind>/<id>", at most 256 characters
    action: tuple[str, str] | None = None  # (label, url): one button


def _html(e: Email) -> str:
    body = "".join(f'<p style="margin:0 0 16px">{html.escape(p)}</p>' for p in e.paragraphs)
    if e.action:
        label, url = (html.escape(x, quote=True) for x in e.action)
        body += (
            f'<p style="margin:24px 0"><a href="{url}" style="background:#1f1e1d;color:#faf9f5;padding:10px 18px;'
            f'border-radius:8px;text-decoration:none;display:inline-block">{label}</a></p>'
        )
    return (
        '<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;font-size:15px;line-height:1.6;'
        f'color:#1f1e1d;max-width:560px;margin:0 auto;padding:24px">{body}'
        '<p style="margin:32px 0 0;color:#6b6a68;font-size:13px">EveryDoc</p></div>'
    )


def _text(e: Email) -> str:
    lines = list(e.paragraphs) + ([f"{e.action[0]}: {e.action[1]}"] if e.action else [])
    return "\n\n".join(lines) + "\n\nEveryDoc\n"


def enabled() -> bool:
    s = get_settings()
    return s.email_provider != "off" and bool(s.resend_api_key)


async def send(e: Email) -> bool:
    """True once Resend accepted the message. False when email is off or the send failed (logged, never raised):
    callers decide whether to retry later."""
    s = get_settings()
    if not enabled():
        log.info("email_skipped", extra={"kind": e.idempotency_key.split("/")[0]})
        return False
    headers = {
        "Authorization": f"Bearer {s.resend_api_key}",
        "Idempotency-Key": e.idempotency_key[:256],
        "User-Agent": "everydoc/1.0",  # Resend refuses requests without one (403)
    }
    payload = {"from": s.email_from, "to": [e.to], "subject": e.subject, "html": _html(e), "text": _text(e)}
    try:
        async with httpx.AsyncClient(timeout=15, transport=transport) as c:
            r = await c.post(RESEND_URL, json=payload, headers=headers)
    except httpx.HTTPError:
        log.warning("email_failed", extra={"kind": e.idempotency_key.split("/")[0], "status": "network"})
        return False
    if r.status_code != 200:
        log.warning("email_failed", extra={"kind": e.idempotency_key.split("/")[0], "status": r.status_code})
        return False
    return True
