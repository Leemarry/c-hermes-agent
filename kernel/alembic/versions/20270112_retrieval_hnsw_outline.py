"""Add pgvector 1024-dim partial HNSW index and composite tenant/drawer index for hybrid retrieval."""

from alembic import op

revision = '20270112_retrieval_hnsw_outline'
down_revision = '20270111_chat_context_compact'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        'CREATE INDEX IF NOT EXISTS ix_document_chunks_tenant_drawer '
        'ON document_chunks (tenant_id, drawer_id)'
    )
    op.execute(
        'CREATE INDEX IF NOT EXISTS ix_document_chunks_embedding_hnsw_1024 '
        'ON document_chunks USING hnsw ((embedding::vector(1024)) vector_cosine_ops) '
        'WITH (m = 16, ef_construction = 64) '
        'WHERE embedding IS NOT NULL AND vector_dims(embedding) = 1024'
    )


def downgrade() -> None:
    op.execute('DROP INDEX IF EXISTS ix_document_chunks_embedding_hnsw_1024')
    op.execute('DROP INDEX IF EXISTS ix_document_chunks_tenant_drawer')
