"""Add registered_services table for independent business service registry."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20261231_registered_services'
down_revision = '20261231_user_model_profiles'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(DDL("""
        CREATE TABLE IF NOT EXISTS registered_services (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'::uuid REFERENCES tenants(id) ON DELETE RESTRICT,
            service_id character varying(64) NOT NULL,
            name character varying(160) NOT NULL,
            version character varying(32) NOT NULL DEFAULT '0.1.0',
            api_base_url character varying(512) NOT NULL DEFAULT '',
            web_entry_url character varying(512) NOT NULL DEFAULT '',
            status character varying(16) NOT NULL DEFAULT 'active',
            manifest_json jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            updated_at timestamp with time zone NOT NULL DEFAULT now()
        )
    """))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_registered_services_tenant_id ON registered_services (tenant_id)'))
    op.execute(DDL('CREATE UNIQUE INDEX IF NOT EXISTS ix_registered_services_service_id ON registered_services (service_id)'))


def downgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS registered_services'))
