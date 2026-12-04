"""Rate-limit windows, the retention clock on documents, and account deletion requests.

`rate_limits` is UNLOGGED (fast, no WAL; a crash only forgets recent counts) and holds hashed keys, no owner: no RLS.
`account_deletions` is owner-held, so it gets the same RLS policy as every other owner table (0018).

Revision ID: 0019_retention_ratelimits
Revises: 0018_row_level_security
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0019_retention_ratelimits"
down_revision = "0018_row_level_security"

_RULE = (
    "(current_setting('everydoc.scope', true) = 'system') OR ("
    "owner_id = nullif(current_setting('everydoc.owner_id', true), '')::uuid AND "
    "workspace_id = nullif(current_setting('everydoc.workspace_id', true), '')::uuid)"
)


def upgrade() -> None:
    op.execute(
        "CREATE UNLOGGED TABLE rate_limits (key bytea NOT NULL, window_start bigint NOT NULL, hits integer NOT NULL, "
        "PRIMARY KEY (key, window_start))"
    )
    op.add_column(
        "documents", sa.Column("last_opened_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)
    )
    op.execute("UPDATE documents SET last_opened_at = created_at")
    op.add_column("documents", sa.Column("retention_warned_at", sa.DateTime(timezone=True)))
    op.create_index("ix_documents_last_opened_at", "documents", ["last_opened_at"])
    op.create_table(
        "account_deletions",
        sa.Column("owner_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("purge_after", sa.DateTime(timezone=True), nullable=False, index=True),
    )
    op.execute("ALTER TABLE account_deletions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE account_deletions FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant ON account_deletions USING ({_RULE}) WITH CHECK ({_RULE})")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON account_deletions TO everydoc_app")


def downgrade() -> None:
    op.drop_table("account_deletions")
    op.drop_index("ix_documents_last_opened_at", "documents")
    op.drop_column("documents", "retention_warned_at")
    op.drop_column("documents", "last_opened_at")
    op.drop_table("rate_limits")
