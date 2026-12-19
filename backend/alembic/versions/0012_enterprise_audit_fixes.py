"""Concurrency and audit hardening: per-relay shares, versioned wiki/chunk uniqueness, org pool singleton."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0012_enterprise_audit_fixes'
down_revision = '0011_enterprise_features'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('asset_shares', sa.Column('relay_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.create_index('ix_asset_shares_relay_id', 'asset_shares', ['relay_id'], unique=False)

    # Keep historical relay->share links 1:1 before introducing per-relay uniqueness.
    op.execute("""
        UPDATE asset_relays r SET share_id = NULL
        WHERE r.share_id IS NOT NULL AND r.id NOT IN (
            SELECT DISTINCT ON (share_id) id FROM asset_relays
            WHERE share_id IS NOT NULL ORDER BY share_id, created_at, id
        )
    """)
    op.execute("""
        UPDATE asset_shares s SET relay_id = r.id
        FROM asset_relays r WHERE r.share_id = s.id AND s.relay_id IS NULL
    """)
    op.execute("ALTER TABLE asset_shares DROP CONSTRAINT IF EXISTS uq_asset_share_user")
    op.execute("ALTER TABLE asset_shares DROP CONSTRAINT IF EXISTS uq_asset_share_relay")
    op.execute("DROP INDEX IF EXISTS uq_asset_share_user_manual")
    op.execute("DROP INDEX IF EXISTS uq_asset_share_relay")
    op.execute("CREATE UNIQUE INDEX uq_asset_share_user_manual ON asset_shares (asset_id, target_user_id) WHERE relay_id IS NULL")
    op.execute("CREATE UNIQUE INDEX uq_asset_share_relay ON asset_shares (relay_id) WHERE relay_id IS NOT NULL")

    op.add_column('wiki_revisions', sa.Column('base_revision_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.execute("""
        WITH ranked AS (
            SELECT id, row_number() OVER (PARTITION BY wiki_page_id ORDER BY revision_num, created_at, id) AS rn
            FROM wiki_revisions
        )
        UPDATE wiki_revisions w SET revision_num = ranked.rn
        FROM ranked WHERE w.id = ranked.id AND w.revision_num <> ranked.rn
    """)
    op.execute("ALTER TABLE wiki_revisions DROP CONSTRAINT IF EXISTS uq_wiki_revision_page_num")
    op.create_unique_constraint('uq_wiki_revision_page_num', 'wiki_revisions', ['wiki_page_id', 'revision_num'])

    op.execute("""
        DELETE FROM document_chunks a USING document_chunks b
        WHERE a.asset_version_id = b.asset_version_id AND a.chunk_index = b.chunk_index
          AND a.wiki_page_id IS NULL AND b.wiki_page_id IS NULL
          AND a.asset_version_id IS NOT NULL AND a.ctid > b.ctid
    """)
    op.execute("""
        DELETE FROM document_chunks a USING document_chunks b
        WHERE a.wiki_page_id = b.wiki_page_id AND a.chunk_index = b.chunk_index
          AND a.wiki_page_id IS NOT NULL AND a.ctid > b.ctid
    """)
    op.execute("DROP INDEX IF EXISTS uq_document_chunk_asset_idx")
    op.execute("DROP INDEX IF EXISTS uq_document_chunk_wiki_idx")
    op.execute("CREATE UNIQUE INDEX uq_document_chunk_asset_idx ON document_chunks (asset_version_id, chunk_index) WHERE asset_version_id IS NOT NULL AND wiki_page_id IS NULL")
    op.execute("CREATE UNIQUE INDEX uq_document_chunk_wiki_idx ON document_chunks (wiki_page_id, chunk_index) WHERE wiki_page_id IS NOT NULL")

    op.execute("""
        UPDATE quota_pools qp SET status = 'archived'
        WHERE qp.pool_type = 'org_public' AND qp.status = 'active'
          AND EXISTS (
              SELECT 1 FROM quota_pools qp2
              WHERE qp2.tenant_id = qp.tenant_id AND qp2.pool_type = 'org_public' AND qp2.status = 'active'
                AND (qp2.created_at, qp2.id) < (qp.created_at, qp.id)
          )
          AND NOT EXISTS (SELECT 1 FROM drawers d WHERE d.quota_pool_id = qp.id)
    """)
    op.execute("DROP INDEX IF EXISTS uq_quota_pool_org_public_active")
    op.execute("CREATE UNIQUE INDEX uq_quota_pool_org_public_active ON quota_pools (tenant_id, pool_type) WHERE pool_type = 'org_public' AND status = 'active'")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_quota_pool_org_public_active")
    op.execute("DROP INDEX IF EXISTS uq_document_chunk_wiki_idx")
    op.execute("DROP INDEX IF EXISTS uq_document_chunk_asset_idx")
    op.drop_constraint('uq_wiki_revision_page_num', 'wiki_revisions', type_='unique')
    op.drop_column('wiki_revisions', 'base_revision_id')
    op.execute("DELETE FROM asset_relays WHERE share_id IN (SELECT id FROM asset_shares WHERE relay_id IS NOT NULL)")
    op.execute("DELETE FROM asset_shares WHERE relay_id IS NOT NULL")
    op.execute("DROP INDEX IF EXISTS uq_asset_share_relay")
    op.execute("DROP INDEX IF EXISTS uq_asset_share_user_manual")
    op.create_unique_constraint('uq_asset_share_user', 'asset_shares', ['asset_id', 'target_user_id'])
    op.drop_index('ix_asset_shares_relay_id', table_name='asset_shares')
    op.drop_column('asset_shares', 'relay_id')
