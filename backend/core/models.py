"""ORM models. Every table carries owner_id + workspace_id; every query must filter on both."""

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.config import get_settings
from backend.core.db import Base


class Owned:
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class Document(Owned, Base):
    __tablename__ = "documents"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(512))
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = _now()
    last_opened_at: Mapped[datetime] = _now()  # the retention clock (lifecycle/retention.py); bumped at most daily
    retention_warned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # cleared when opened


class DocumentVersion(Owned, Base):
    """Immutable original + its ingestion state (one ingestion job per version)."""

    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "version"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str] = mapped_column(String(512))
    storage_key: Mapped[str] = mapped_column(String(256))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    detected_format: Mapped[str | None] = mapped_column(String(32))
    page_count: Mapped[int | None] = mapped_column(Integer)
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(32), index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    stage_detail: Mapped[str | None] = mapped_column(String(256))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_detail: Mapped[str | None] = mapped_column(Text)
    queue_job_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Block(Owned, Base):
    __tablename__ = "blocks"
    __table_args__ = (
        UniqueConstraint("version_id", "block_id"),
        Index("ix_blocks_version_ordinal", "version_id", "ordinal"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"))
    block_id: Mapped[str] = mapped_column(String(128))
    ordinal: Mapped[int] = mapped_column(Integer)
    page: Mapped[int | None] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(32))
    content: Mapped[str] = mapped_column(Text)
    source_location: Mapped[dict[str, Any]] = mapped_column(JSONB)
    format_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    confidence: Mapped[float | None] = mapped_column(Float)
    section_path: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    token_estimate: Mapped[int] = mapped_column(Integer)


class Chunk(Owned, Base):
    __tablename__ = "chunks"
    # No vector index: queries are per version, and an approximate global index misses a version's chunks (0017).
    __table_args__ = (Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    block_ids: Mapped[list[str]] = mapped_column(ARRAY(Text))
    text: Mapped[str] = mapped_column(Text)
    tsv: Mapped[Any] = mapped_column(TSVECTOR, Computed("to_tsvector('english', text)", persisted=True))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(get_settings().embed_dim))
    embedding_model: Mapped[str | None] = mapped_column(String(128))


class Correction(Owned, Base):
    """The owner's corrections to one version's extracted text (an audio transcript): word edits over the format's
    own word indices and speaker names. The original and its renditions stay unchanged."""

    __tablename__ = "corrections"
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_versions.id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(Integer, default=0)  # bumped on every change: a stale editor is refused
    edits: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)  # [{start, end, text}]
    speakers: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)  # {"1": "Anna"}
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChatSession(Owned, Base):
    """One conversation about one document. Its messages are the only context the model sees."""

    __tablename__ = "chat_sessions"
    __table_args__ = (Index("ix_chat_sessions_owner_updated", "owner_id", "updated_at"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    title: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Message(Owned, Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_session_created", "session_id", "created_at"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"))
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="complete")
    segments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    usage: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    reasoning: Mapped[str | None] = mapped_column(Text)  # model thought summaries (not evidence)
    suggestion: Mapped[str | None] = mapped_column(Text)  # older answers' next-step hint (not evidence)
    followups: Mapped[list[str] | None] = mapped_column(JSONB)  # up to 3 next questions (not evidence)
    web: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # web lookup result (not document evidence)
    rewrite: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # a question asked again in a style: {style}
    selection: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # a question about a selection: {label, text, area}
    feedback: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # reader rating: {rating, reasons, note}
    created_at: Mapped[datetime] = _now()


class SharedLink(Owned, Base):
    """A public, read-only snapshot of one answer or a whole conversation, opened by its token until it expires."""

    __tablename__ = "shared_links"
    __table_args__ = (Index("ix_shared_links_owner_created", "owner_id", "created_at"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True)
    message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # the answer, for kind "message"
    kind: Mapped[str] = mapped_column(String(16))  # message | thread
    access: Mapped[str] = mapped_column(String(16), default="sources")  # sources | document (Pro)
    version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # the document version shared
    title: Mapped[str] = mapped_column(String(200))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)  # what viewers see; never the document file
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuditLog(Owned, Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(128))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    at: Mapped[datetime] = _now()


class Workspace(Base):
    """A user's space for documents and conversations. One personal workspace per user for now."""

    __tablename__ = "workspaces"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = _now()


class User(Base):
    """An EveryDoc account. `id` is the stable owner_id of everything it owns; `auth_sub` is the auth provider's user id
    (JWT `sub`), which changes if the identity is recreated."""

    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    auth_sub: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)  # lower-case
    username: Mapped[str | None] = mapped_column(String(32), unique=True)  # lower-case; optional (Google sign-in)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    created_at: Mapped[datetime] = _now()


class Feedback(Owned, Base):
    """A message the user sent from their profile: feedback or a support request. Read by the team, never logged."""

    __tablename__ = "feedback"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(16))  # feedback | support
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class Profile(Base):
    """Per-user settings shown on the profile page. Today: the profile picture, stored like any other file."""

    __tablename__ = "profiles"
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    avatar_key: Mapped[str | None] = mapped_column(String(256))
    avatar_type: Mapped[str | None] = mapped_column(String(32))
    updated_at: Mapped[datetime] = _now()


class Invite(Base):
    """Email allowed to use the app while sign-up is closed. System table, managed by the admin API."""

    __tablename__ = "invites"
    email: Mapped[str] = mapped_column(String(320), primary_key=True)  # lower-case
    created_at: Mapped[datetime] = _now()


class Subscription(Base):
    """An owner's paid plan or trial. No row (or an ended one) means Free. Written only by trusted code: the trial
    on first sign-in, the admin API and, later, the billing webhook."""

    __tablename__ = "subscriptions"
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    plan: Mapped[str] = mapped_column(String(16))  # "pro"
    status: Mapped[str] = mapped_column(String(16))  # trialing | active | past_due | canceled
    current_period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str | None] = mapped_column(String(16))  # "razorpay", "admin", None for a trial
    provider_customer_id: Mapped[str | None] = mapped_column(String(128))
    provider_subscription_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Usage(Base):
    """Metered use per owner and period ("2026-12-02" a day, "2026-12" a month, "life" for ever)."""

    __tablename__ = "usage"
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    metric: Mapped[str] = mapped_column(String(32), primary_key=True)
    period: Mapped[str] = mapped_column(String(10), primary_key=True)
    used: Mapped[int] = mapped_column(Integer, default=0)


class AccountDeletion(Owned, Base):
    """A requested account deletion: the account is locked now and purged at `purge_after` unless restored."""

    __tablename__ = "account_deletions"
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    requested_at: Mapped[datetime] = _now()
    purge_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
