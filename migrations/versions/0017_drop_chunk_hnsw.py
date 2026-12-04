"""Drop the global HNSW index on chunks.embedding: every vector query is for one document version.

pgvector filters an approximate index scan after it (about 40 candidates by default), so with many documents a
version's own chunks were mostly missed. Without it, Postgres reads ix_chunks_version_id and ranks exactly.

Revision ID: 0017_drop_chunk_hnsw
Revises: 0016_message_followups
"""

from alembic import op

revision = "0017_drop_chunk_hnsw"
down_revision = "0016_message_followups"


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_chunks_embedding_hnsw")


def downgrade() -> None:
    op.execute("CREATE INDEX ix_chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops)")
