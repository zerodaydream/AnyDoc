"""A question about a region the reader selected keeps what was selected: {label, text, area}, never the picture.

Revision ID: 0020_message_selection
Revises: 0019_retention_ratelimits
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020_message_selection"
down_revision = "0019_retention_ratelimits"


def upgrade() -> None:
    op.add_column("messages", sa.Column("selection", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "selection")
