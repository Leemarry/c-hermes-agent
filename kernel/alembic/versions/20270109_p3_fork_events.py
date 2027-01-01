"""Add drawers.forked_from_drawer_id and external event subscription/delivery tables (Round 2 W11)."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270109_p3_fork_events'
down_revision = '20270108_collab_flow_tpl'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        DDL(
            """
            ALTER TABLE drawers
            ADD COLUMN IF NOT EXISTS forked_from_drawer_id uuid
            REFERENCES drawers(id) ON DELETE SET NULL
            """
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_drawers_forked_from_drawer_id '
            'ON drawers (forked_from_drawer_id)'
        )
    )
    op.execute(
        DDL(
            """
            CREATE TABLE IF NOT EXISTS external_event_subscriptions (
                id uuid PRIMARY KEY,
                tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
                service_id varchar(64) NOT NULL,
                name varchar(120) NOT NULL,
                event_types_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                drawer_id uuid REFERENCES drawers(id) ON DELETE CASCADE,
                delivery_mode varchar(16) NOT NULL DEFAULT 'webhook',
                webhook_url varchar(512),
                signing_secret_encrypted text,
                is_enabled boolean NOT NULL DEFAULT true,
                created_by uuid NOT NULL REFERENCES users(id),
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT ck_ext_ev_sub_mode CHECK (delivery_mode IN ('webhook', 'sse'))
            )
            """
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_external_event_subscriptions_tenant_id '
            'ON external_event_subscriptions (tenant_id)'
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_external_event_subscriptions_service_id '
            'ON external_event_subscriptions (service_id)'
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_external_event_subscriptions_drawer_id '
            'ON external_event_subscriptions (drawer_id)'
        )
    )
    op.execute(
        DDL(
            """
            CREATE TABLE IF NOT EXISTS external_event_deliveries (
                id uuid PRIMARY KEY,
                tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
                subscription_id uuid NOT NULL REFERENCES external_event_subscriptions(id) ON DELETE CASCADE,
                event_id varchar(64) NOT NULL,
                event_type varchar(64) NOT NULL,
                drawer_id uuid,
                payload_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                status varchar(24) NOT NULL DEFAULT 'pending',
                attempt_count integer NOT NULL DEFAULT 0,
                max_attempts integer NOT NULL DEFAULT 3,
                next_retry_at timestamptz,
                http_status integer,
                last_error text NOT NULL DEFAULT '',
                delivered_at timestamptz,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT ck_ext_ev_deliv_status CHECK (status IN ('pending', 'delivered', 'retrying', 'failed'))
            )
            """
        )
    )
    for col in ('tenant_id', 'subscription_id', 'event_id', 'event_type', 'status', 'next_retry_at'):
        op.execute(
            DDL(
                f'CREATE INDEX IF NOT EXISTS ix_external_event_deliveries_{col} '
                f'ON external_event_deliveries ({col})'
            )
        )


def downgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS external_event_deliveries'))
    op.execute(DDL('DROP TABLE IF EXISTS external_event_subscriptions'))
    op.execute(DDL('DROP INDEX IF EXISTS ix_drawers_forked_from_drawer_id'))
    op.execute(DDL('ALTER TABLE drawers DROP COLUMN IF EXISTS forked_from_drawer_id'))
