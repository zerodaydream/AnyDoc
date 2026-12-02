"""plans: subscriptions (paid plan or trial per owner) and usage counters

Revision ID: 0010_plans
Revises: 0009_user_auth_sub
"""

import sqlalchemy as sa
from alembic import op

revision = "0010_plans"
down_revision = "0009_user_auth_sub"


def upgrade() -> None:
    op.create_table(
        "subscriptions",
        sa.Column("owner_id", sa.UUID(), primary_key=True),
        sa.Column("plan", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider", sa.String(16), nullable=True),
        sa.Column("provider_customer_id", sa.String(128), nullable=True),
        sa.Column("provider_subscription_id", sa.String(128), nullable=True, unique=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "usage",
        sa.Column("owner_id", sa.UUID(), primary_key=True),
        sa.Column("metric", sa.String(32), primary_key=True),
        sa.Column("period", sa.String(10), primary_key=True),
        sa.Column("used", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_table("usage")
    op.drop_table("subscriptions")
