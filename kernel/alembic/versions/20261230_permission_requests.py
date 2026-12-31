"""Add permission_requests table for employee feature-permission requests."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20261230_perm_reqs'
down_revision = 'v3_initial'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(DDL("""
CREATE TABLE IF NOT EXISTS permission_requests (
    id uuid NOT NULL PRIMARY KEY,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    applicant_user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    permission_key character varying(64) NOT NULL,
    reason text DEFAULT '' NOT NULL,
    status character varying(32) DEFAULT 'pending' NOT NULL,
    decided_by_user_id uuid REFERENCES users(id),
    decision_note text DEFAULT '' NOT NULL,
    decided_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
)
"""))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_permission_requests_tenant_id ON permission_requests (tenant_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_permission_requests_applicant ON permission_requests (applicant_user_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_permission_requests_status ON permission_requests (status)'))


def downgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS permission_requests'))
