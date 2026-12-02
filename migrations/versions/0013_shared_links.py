"""shared links: public, read-only snapshots of an answer or a conversation, opened by token until they expire

Revision ID: 0013_shared_links
Revises: 0012_question_rewrite
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0013_shared_links"
down_revision = "0012_question_rewrite"


def upgrade() -> None:
    op.create_table(
        "shared_links",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("token", sa.String(64), nullable=False, unique=True),
        sa.Column("session_id", sa.UUID(), sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("message_id", sa.UUID(), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_shared_links_owner_id", "shared_links", ["owner_id"])
    op.create_index("ix_shared_links_workspace_id", "shared_links", ["workspace_id"])
    op.create_index("ix_shared_links_session_id", "shared_links", ["session_id"])
    op.create_index("ix_shared_links_owner_created", "shared_links", ["owner_id", "created_at"])


def downgrade() -> None:
    op.drop_table("shared_links")
