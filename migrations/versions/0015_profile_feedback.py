"""profiles (picture) and feedback (messages users send from their profile)

Revision ID: 0015_profile_feedback
Revises: 0014_share_access
"""

import sqlalchemy as sa
from alembic import op

revision = "0015_profile_feedback"
down_revision = "0014_share_access"


def upgrade() -> None:
    op.create_table(
        "feedback",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("owner_id", sa.UUID(), nullable=False, index=True),
        sa.Column("workspace_id", sa.UUID(), nullable=False, index=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "profiles",
        sa.Column("owner_id", sa.UUID(), primary_key=True),
        sa.Column("avatar_key", sa.String(256), nullable=True),
        sa.Column("avatar_type", sa.String(32), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("profiles")
    op.drop_table("feedback")
