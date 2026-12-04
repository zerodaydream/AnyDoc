"""messages.followups: up to 3 follow-up questions offered under an answer

Revision ID: 0016_message_followups
Revises: 0015_profile_feedback
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0016_message_followups"
down_revision = "0015_profile_feedback"


def upgrade() -> None:
    op.add_column("messages", sa.Column("followups", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "followups")
