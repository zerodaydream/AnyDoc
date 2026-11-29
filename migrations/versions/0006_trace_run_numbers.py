"""trace run numbers: each top-level LangSmith trace is named run_<n> from this sequence

Revision ID: 0006_trace_run_numbers
Revises: 0005_message_web
"""

from alembic import op

revision = "0006_trace_run_numbers"
down_revision = "0005_message_web"


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS trace_runs")


def downgrade() -> None:
    op.execute("DROP SEQUENCE IF EXISTS trace_runs")
