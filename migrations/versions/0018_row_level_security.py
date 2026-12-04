"""Row Level Security on every owner-held table: the database refuses another owner's rows even if a query forgets.

Each app transaction runs `SET LOCAL ROLE everydoc_app` (no BYPASSRLS) and sets `everydoc.owner_id` /
`everydoc.workspace_id`, or `everydoc.scope = 'system'` for the few cross-owner paths (core/db.py). With nothing set
a transaction sees no rows. The login role may be a superuser locally: switching role is what makes the policies
apply to it.

Revision ID: 0018_row_level_security
Revises: 0017_drop_chunk_hnsw
"""

from alembic import op

revision = "0018_row_level_security"
down_revision = "0017_drop_chunk_hnsw"

ROLE = "everydoc_app"
_SYSTEM = "current_setting('everydoc.scope', true) = 'system'"
_OWNER = "nullif(current_setting('everydoc.owner_id', true), '')::uuid"
_WORKSPACE = "nullif(current_setting('everydoc.workspace_id', true), '')::uuid"

# table -> the condition that makes a row the current owner's.
TABLES = {
    **{
        t: f"owner_id = {_OWNER} AND workspace_id = {_WORKSPACE}"
        for t in (
            *("documents", "document_versions", "blocks", "chunks", "chat_sessions", "messages"),
            *("corrections", "shared_links", "feedback", "audit_log"),
        )
    },
    **{t: f"owner_id = {_OWNER}" for t in ("profiles", "subscriptions", "usage")},
    "workspaces": f"owner_id = {_OWNER} AND id = {_WORKSPACE}",
    "users": f"id = {_OWNER}",
}


def upgrade() -> None:
    op.execute(f"""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
                CREATE ROLE {ROLE} NOLOGIN NOBYPASSRLS;
            END IF;
        END $$""")
    op.execute(f"GRANT {ROLE} TO CURRENT_USER")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {ROLE}")
    op.execute(f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {ROLE}")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {ROLE}")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {ROLE}")
    for table, own in TABLES.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        rule = f"({_SYSTEM}) OR ({own})"
        op.execute(f"CREATE POLICY tenant ON {table} USING ({rule}) WITH CHECK ({rule})")


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM {ROLE}")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM {ROLE}")
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {ROLE}")
    op.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {ROLE}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {ROLE}")  # the role stays: it is cluster-wide
