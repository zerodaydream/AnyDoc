"""answer feedback: the reader's thumbs up or down (with optional reasons and note) on an answer

Revision ID: 0011_answer_feedback
Revises: 0010_plans
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011_answer_feedback"
down_revision = "0010_plans"


def upgrade() -> None:
    op.add_column("messages", sa.Column("feedback", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "feedback")
