"""Idle-document retention (SUBSCRIPTION.md): a Free document unopened for RETENTION_IDLE_DAYS is deleted, after an
email RETENTION_WARN_DAYS before. A paid plan keeps everything until RETENTION_GRACE_DAYS after it ends.

One rule, `scheduled`, gives the deletion date the job acts on and the viewer shows. Opening a document resets it."""

import logging
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.billing.plans import PAID
from backend.core.config import get_settings
from backend.core.db import system_session, tenant_session
from backend.core.errors import Conflict
from backend.core.models import Document, Subscription, User
from backend.core.purge import ensure_not_busy, purge_document
from backend.notify import email
from backend.security.auth import Principal

log = logging.getLogger(__name__)


def active() -> bool:
    s = get_settings()
    return s.retention_enabled and s.plans_enabled


def scheduled(
    last_opened: datetime, warned: datetime | None, sub: Subscription | None, now: datetime
) -> datetime | None:
    """When this document will be deleted, or None while it is kept (retention off, or a paid plan in force).
    Never sooner than RETENTION_WARN_DAYS after the warning (or after now, if none went yet)."""
    if not active():
        return None
    s = get_settings()
    due = last_opened + timedelta(days=s.retention_idle_days)
    if sub is not None:
        if sub.status in PAID and sub.current_period_end > now:
            return None
        due = max(due, sub.current_period_end + timedelta(days=s.retention_grace_days))
    return max(due, (warned or now) + timedelta(days=s.retention_warn_days))


def shown(when: datetime | None, now: datetime) -> datetime | None:
    """The date the document list shows: only once it is within the warning window."""
    return when if when and when <= now + timedelta(days=get_settings().retention_warn_days) else None


async def touch(db: AsyncSession, p: Principal, document_id: uuid.UUID) -> None:
    """The owner opened or asked about it: restart its clock and clear any warning. Writes at most once a day."""
    await db.execute(
        update(Document)
        .where(
            Document.id == document_id,
            Document.owner_id == p.owner_id,
            Document.workspace_id == p.workspace_id,
            or_(
                Document.last_opened_at < datetime.now(UTC) - timedelta(days=1),
                Document.retention_warned_at.isnot(None),
            ),
        )
        .values(last_opened_at=datetime.now(UTC), retention_warned_at=None)
    )
    await db.commit()


async def sweep(now: datetime) -> dict[str, int]:
    """Warn owners whose documents fall due within the warning window, and delete those past their date."""
    if not active():
        return {"warned": 0, "deleted": 0}
    s = get_settings()
    cutoff = now + timedelta(days=s.retention_warn_days - s.retention_idle_days)  # can't be due sooner otherwise
    async with system_session() as db:  # every owner's documents: retention is a service-wide policy
        rows = (
            await db.execute(
                select(Document, Subscription, User.email)
                .outerjoin(Subscription, Subscription.owner_id == Document.owner_id)
                .outerjoin(User, User.id == Document.owner_id)
                .where(Document.last_opened_at < cutoff)
            )
        ).all()
    to_warn: dict[tuple[uuid.UUID, uuid.UUID], list[tuple[Document, datetime]]] = defaultdict(list)
    to_delete: list[Document] = []
    emails: dict[uuid.UUID, str | None] = {}
    for doc, sub, address in rows:
        when = scheduled(doc.last_opened_at, doc.retention_warned_at, sub, now)
        if when is None:
            continue
        emails[doc.owner_id] = address
        if doc.retention_warned_at is None:
            to_warn[(doc.owner_id, doc.workspace_id)].append((doc, when))
        elif when <= now:
            to_delete.append(doc)
    warned = sum([await _warn(owner, ws, docs, emails[owner], now) for (owner, ws), docs in to_warn.items()])
    deleted = sum([await _delete(doc) for doc in to_delete])
    return {"warned": warned, "deleted": deleted}


async def _warn(
    owner: uuid.UUID, ws: uuid.UUID, docs: list[tuple[Document, datetime]], address: str | None, now: datetime
) -> int:
    """One email per owner listing what will go and when. Marked warned once sent, or when there is no way to send
    (email off, no address): the document list then shows the date instead."""
    first = min(when for _, when in docs)
    if address and email.enabled():
        names = [d.title for d, _ in docs[:5]] + ([f"and {len(docs) - 5} more"] if len(docs) > 5 else [])
        sent = await email.send(
            email.Email(
                to=address,
                subject=f"{len(docs)} document{'s' if len(docs) > 1 else ''} will be deleted on {first:%-d %B}",
                paragraphs=(
                    f"These documents haven't been opened in {get_settings().retention_idle_days} days. On the Free "
                    f"plan, EveryDoc deletes idle documents to keep storage free for everyone.",
                    "\n".join(names),
                    f"They will be deleted on {first:%-d %B %Y}. Open any of them before then to keep it, or upgrade "
                    "to Pro to keep everything.",
                ),
                idempotency_key=f"retention-warning/{owner}/{now:%Y-%m-%d}",
                action=("Open EveryDoc", get_settings().app_url),
            )
        )
        if not sent:
            return 0  # try again tomorrow; nothing is deleted before a warning
    async with tenant_session(owner, ws) as db:
        await db.execute(
            update(Document)
            .where(Document.id.in_([d.id for d, _ in docs]), Document.retention_warned_at.is_(None))
            .values(retention_warned_at=now)
        )
        await db.commit()
    return len(docs)


async def _delete(doc: Document) -> int:
    p = Principal(doc.owner_id, doc.workspace_id, "system:retention")
    async with tenant_session(doc.owner_id, doc.workspace_id) as db:
        opened = await db.scalar(
            select(Document.last_opened_at).where(Document.id == doc.id, Document.retention_warned_at.isnot(None))
        )
        if opened != doc.last_opened_at:
            return 0  # opened since the scan (or already gone): kept
        try:
            await ensure_not_busy(db, p, doc.id)
        except Conflict:
            return 0  # re-uploaded and processing: not idle
        await purge_document(db, p, doc.id, reason="retention")
    return 1
