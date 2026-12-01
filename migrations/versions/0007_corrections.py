"""corrections: the owner's edits to an extracted transcript, kept apart from the original

Revision ID: 0007_corrections
Revises: 0006_trace_run_numbers
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007_corrections"
down_revision = "0006_trace_run_numbers"


def upgrade() -> None:
    op.create_table(
        "corrections",
        sa.Column(
            "version_id",
            sa.UUID(),
            sa.ForeignKey("document_versions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("edits", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("speakers", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
    )
    op.create_index("ix_corrections_owner_id", "corrections", ["owner_id"])
    op.create_index("ix_corrections_workspace_id", "corrections", ["workspace_id"])


def downgrade() -> None:
    op.drop_table("corrections")
