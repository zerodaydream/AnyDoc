"""question rewrite: a question asked again in another style (more detail, shorter, simpler) records that style

Revision ID: 0012_question_rewrite
Revises: 0011_answer_feedback
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0012_question_rewrite"
down_revision = "0011_answer_feedback"


def upgrade() -> None:
    op.add_column("messages", sa.Column("rewrite", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "rewrite")
