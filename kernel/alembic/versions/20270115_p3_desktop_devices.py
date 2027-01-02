"""Add desktop_worker_devices table for Phase 3 outbound worker MCP reverse bridge."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270115_p3_desktop_devices'
down_revision = '20270114_p2_artifacts_mcp'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        DDL(
            """
            CREATE TABLE IF NOT EXISTS desktop_worker_devices (
                id uuid PRIMARY KEY,
                tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
                user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                device_name varchar(120) NOT NULL,
                device_fingerprint varchar(128) NOT NULL DEFAULT '',
                platform varchar(24) NOT NULL DEFAULT 'windows',
                app_version varchar(32) NOT NULL DEFAULT '3.0.0',
                allowed_root_label varchar(255) NOT NULL DEFAULT '',
                policy_json jsonb NOT NULL DEFAULT '{"workspace_mode":"single_dir_whitelist","require_confirm_write":true,"require_confirm_exec":true}'::jsonb,
                bridge_token_hash varchar(128) NOT NULL,
                status varchar(24) NOT NULL DEFAULT 'active',
                last_seen_at timestamptz,
                revoked_at timestamptz,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT ck_desktop_worker_platform CHECK (platform IN ('windows','macos','linux')),
                CONSTRAINT ck_desktop_worker_status CHECK (status IN ('active','revoked'))
            )
            """
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_desktop_worker_devices_tenant_id '
            'ON desktop_worker_devices (tenant_id)'
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_desktop_worker_devices_user_id '
            'ON desktop_worker_devices (user_id)'
        )
    )
    op.execute(
        DDL(
            'CREATE UNIQUE INDEX IF NOT EXISTS ix_desktop_worker_devices_token_hash '
            'ON desktop_worker_devices (bridge_token_hash)'
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_desktop_worker_devices_tenant_user_status '
            'ON desktop_worker_devices (tenant_id, user_id, status)'
        )
    )


def downgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS desktop_worker_devices'))
