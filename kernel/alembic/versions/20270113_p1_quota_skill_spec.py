"""Add is_default_collab on steward_mounts and engineering_spec_json on skill_packages (Doc 32 Phase 1)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '20270113_p1_quota_skill_spec'
down_revision = '20270112_retrieval_hnsw_outline'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'steward_mounts',
        sa.Column(
            'is_default_collab',
            sa.Boolean(),
            nullable=False,
            server_default=sa.text('false'),
        ),
    )
    op.add_column(
        'skill_packages',
        sa.Column(
            'engineering_spec_json',
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column('skill_packages', 'engineering_spec_json')
    op.drop_column('steward_mounts', 'is_default_collab')
