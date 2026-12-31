"""Add per-user reusable custom model profiles (user_model_profiles)."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20261231_user_model_profiles'
down_revision = '20261230_unified_chat'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(DDL("""
        CREATE TABLE IF NOT EXISTS user_model_profiles (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'::uuid REFERENCES tenants(id) ON DELETE RESTRICT,
            owner_user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name character varying(120) NOT NULL,
            base_url character varying(512) NOT NULL,
            api_key_encrypted text NOT NULL DEFAULT '',
            api_protocol character varying(32) NOT NULL DEFAULT 'openai_chat',
            model_id character varying(160) NOT NULL,
            temperature double precision,
            max_tokens integer,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            updated_at timestamp with time zone NOT NULL DEFAULT now()
        )
    """))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_user_model_profiles_tenant_id ON user_model_profiles (tenant_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_user_model_profiles_owner_user_id ON user_model_profiles (owner_user_id)'))


def downgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS user_model_profiles'))
