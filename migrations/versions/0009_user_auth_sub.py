"""user_auth_sub: the auth provider's user id kept apart from EveryDoc's stable owner id

Revision ID: 0009_user_auth_sub
Revises: 0008_accounts
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_user_auth_sub"
down_revision = "0008_accounts"


def upgrade() -> None:
    op.add_column("users", sa.Column("auth_sub", sa.UUID(), nullable=True))
    op.execute("UPDATE users SET auth_sub = id")
    op.alter_column("users", "auth_sub", nullable=False)
    op.create_unique_constraint("uq_users_auth_sub", "users", ["auth_sub"])


def downgrade() -> None:
    op.drop_constraint("uq_users_auth_sub", "users", type_="unique")
    op.drop_column("users", "auth_sub")
