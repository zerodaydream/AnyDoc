"""share access: a link can include the whole document (Pro), pinned to the version shared

Revision ID: 0014_share_access
Revises: 0013_shared_links
"""

import sqlalchemy as sa
from alembic import op

revision = "0014_share_access"
down_revision = "0013_shared_links"


def upgrade() -> None:
    op.add_column("shared_links", sa.Column("access", sa.String(16), nullable=False, server_default="sources"))
    op.add_column("shared_links", sa.Column("version_id", sa.UUID(), nullable=True))


def downgrade() -> None:
    op.drop_column("shared_links", "version_id")
    op.drop_column("shared_links", "access")
