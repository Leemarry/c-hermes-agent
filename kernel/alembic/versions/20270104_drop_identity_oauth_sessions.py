"""Drop the retired Feishu OAuth identity auth session table (pairing code is the only flow)."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270104_drop_oauth_sessions'
down_revision = '20270103_collab_task_canvas_pos'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS external_identity_auth_sessions'))


def downgrade() -> None:
    op.execute(
        DDL(
            """
            CREATE TABLE IF NOT EXISTS external_identity_auth_sessions (
                id uuid NOT NULL,
                user_id uuid NOT NULL,
                platform character varying(32) NOT NULL,
                state_hash character varying(64) NOT NULL,
                expires_at timestamp with time zone NOT NULL,
                consumed_at timestamp with time zone,
                created_at timestamp with time zone DEFAULT now() NOT NULL,
                tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
                CONSTRAINT external_identity_auth_sessions_pkey PRIMARY KEY (id),
                CONSTRAINT external_identity_auth_sessions_state_hash_key UNIQUE (state_hash),
                CONSTRAINT external_identity_auth_sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id),
                CONSTRAINT fk_external_identity_auth_sessions_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT
            )
            """
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_external_identity_auth_sessions_tenant_id '
            'ON external_identity_auth_sessions USING btree (tenant_id)'
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_external_identity_auth_sessions_user_id '
            'ON external_identity_auth_sessions USING btree (user_id)'
        )
    )
