"""Add harness_registrations table for P4 ecosystem (local_private / hermes / byo) privacy exit gate."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270110_p4_harness_reg'
down_revision = '20270109_p3_fork_events'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        DDL(
            """
            CREATE TABLE IF NOT EXISTS harness_registrations (
                id uuid PRIMARY KEY,
                tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
                name varchar(120) NOT NULL,
                harness_type varchar(32) NOT NULL,
                endpoint_url varchar(512) NOT NULL DEFAULT '',
                api_key_hash varchar(128) NOT NULL,
                is_local_private boolean NOT NULL DEFAULT false,
                max_privacy_mode varchar(24) NOT NULL DEFAULT 'cloud_allowed',
                status varchar(16) NOT NULL DEFAULT 'active',
                created_by uuid NOT NULL REFERENCES users(id),
                last_seen_at timestamptz,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT ck_harness_reg_type CHECK (harness_type IN ('platform','local_private','hermes','byo')),
                CONSTRAINT ck_harness_reg_privacy CHECK (max_privacy_mode IN ('cloud_allowed','local_only')),
                CONSTRAINT ck_harness_reg_status CHECK (status IN ('active','disabled'))
            )
            """
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_harness_registrations_tenant_id '
            'ON harness_registrations (tenant_id)'
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_harness_registrations_harness_type '
            'ON harness_registrations (harness_type)'
        )
    )
    op.execute(
        DDL(
            'CREATE UNIQUE INDEX IF NOT EXISTS ix_harness_registrations_api_key_hash '
            'ON harness_registrations (api_key_hash)'
        )
    )


def downgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS harness_registrations'))
