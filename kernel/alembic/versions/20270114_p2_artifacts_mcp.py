"""Expand collab_tasks output_format and add external_mcp_servers table (Doc 32 Phase 2)."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270114_p2_artifacts_mcp'
down_revision = '20270113_p1_quota_skill_spec'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        DDL(
            'ALTER TABLE collab_tasks DROP CONSTRAINT IF EXISTS ck_collab_tasks_output_format'
        )
    )
    op.execute(
        DDL(
            "ALTER TABLE collab_tasks ADD CONSTRAINT ck_collab_tasks_output_format "
            "CHECK (output_format IN ('txt','md','html','svg','png','docx','xlsx','pdf','xmind','pptx'))"
        )
    )
    op.execute(
        DDL(
            """
            CREATE TABLE IF NOT EXISTS external_mcp_servers (
                id uuid PRIMARY KEY,
                tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
                owner_scope varchar(24) NOT NULL DEFAULT 'user_personal',
                owner_user_id uuid REFERENCES users(id) ON DELETE CASCADE,
                name varchar(120) NOT NULL,
                endpoint_url varchar(512) NOT NULL,
                transport varchar(24) NOT NULL DEFAULT 'streamable_http',
                auth_type varchar(24) NOT NULL DEFAULT 'none',
                auth_header_name varchar(64) NOT NULL DEFAULT 'Authorization',
                credential_encrypted text,
                required_scope varchar(64) NOT NULL DEFAULT 'mcp:external:call',
                allowed_tool_names_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                discovered_tools_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                last_probe_status varchar(24) NOT NULL DEFAULT 'untested',
                last_probe_error text NOT NULL DEFAULT '',
                last_probed_at timestamptz,
                is_enabled boolean NOT NULL DEFAULT true,
                created_by uuid NOT NULL REFERENCES users(id),
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT ck_ext_mcp_owner_scope CHECK (owner_scope IN ('org_shared','user_personal')),
                CONSTRAINT ck_ext_mcp_transport CHECK (transport IN ('streamable_http','sse')),
                CONSTRAINT ck_ext_mcp_auth_type CHECK (auth_type IN ('none','bearer','api_key_header')),
                CONSTRAINT ck_ext_mcp_probe_status CHECK (last_probe_status IN ('untested','ok','error'))
            )
            """
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_external_mcp_servers_tenant_id '
            'ON external_mcp_servers (tenant_id)'
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_external_mcp_servers_owner_user_id '
            'ON external_mcp_servers (owner_user_id)'
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_ext_mcp_tenant_scope_enabled '
            'ON external_mcp_servers (tenant_id, owner_scope, is_enabled)'
        )
    )


def downgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS external_mcp_servers'))
    op.execute(
        DDL(
            'ALTER TABLE collab_tasks DROP CONSTRAINT IF EXISTS ck_collab_tasks_output_format'
        )
    )
    op.execute(
        DDL(
            "ALTER TABLE collab_tasks ADD CONSTRAINT ck_collab_tasks_output_format "
            "CHECK (output_format IN ('txt','md','html','svg','png'))"
        )
    )
