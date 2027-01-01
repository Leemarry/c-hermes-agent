"""Add collab_goals, collab_tasks, collab_task_edges, plan_change_proposals, space_chat_rooms, space_chat_messages."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270101_collab_tasks_chat'
down_revision = '20261231_chat_session_archive'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(DDL("""
        CREATE TABLE IF NOT EXISTS collab_goals (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'::uuid REFERENCES tenants(id) ON DELETE RESTRICT,
            drawer_id uuid NOT NULL REFERENCES drawers(id) ON DELETE CASCADE,
            title character varying(200) NOT NULL,
            description text NOT NULL DEFAULT '',
            owner_user_id uuid NOT NULL REFERENCES users(id),
            due_at timestamp with time zone,
            status character varying(32) NOT NULL DEFAULT 'active',
            origin_id uuid,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            updated_at timestamp with time zone NOT NULL DEFAULT now(),
            CONSTRAINT ck_collab_goals_status CHECK (status IN ('draft','active','completed','archived'))
        )
    """))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_goals_tenant_id ON collab_goals (tenant_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_goals_drawer_id ON collab_goals (drawer_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_goals_owner_user_id ON collab_goals (owner_user_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_goals_origin_id ON collab_goals (origin_id)'))

    op.execute(DDL("""
        CREATE TABLE IF NOT EXISTS collab_tasks (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'::uuid REFERENCES tenants(id) ON DELETE RESTRICT,
            drawer_id uuid NOT NULL REFERENCES drawers(id) ON DELETE CASCADE,
            goal_id uuid NOT NULL REFERENCES collab_goals(id) ON DELETE CASCADE,
            title character varying(240) NOT NULL,
            description text NOT NULL DEFAULT '',
            assignee_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            status character varying(32) NOT NULL DEFAULT 'todo',
            priority character varying(16) NOT NULL DEFAULT 'medium',
            due_at timestamp with time zone,
            kanban_order integer NOT NULL DEFAULT 0,
            source_kind character varying(24) NOT NULL DEFAULT 'manual',
            origin_id uuid,
            parent_asset_id uuid,
            version integer NOT NULL DEFAULT 1,
            created_by_user_id uuid NOT NULL REFERENCES users(id),
            created_by_agent_token_id uuid,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            updated_at timestamp with time zone NOT NULL DEFAULT now(),
            CONSTRAINT ck_collab_tasks_status CHECK (status IN ('todo','in_progress','waiting_approval','done','blocked')),
            CONSTRAINT ck_collab_tasks_priority CHECK (priority IN ('low','medium','high','urgent')),
            CONSTRAINT ck_collab_tasks_source_kind CHECK (source_kind IN ('manual','ai_breakdown'))
        )
    """))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_tasks_tenant_id ON collab_tasks (tenant_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_tasks_drawer_id ON collab_tasks (drawer_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_tasks_goal_id ON collab_tasks (goal_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_tasks_assignee_user_id ON collab_tasks (assignee_user_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_tasks_origin_id ON collab_tasks (origin_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_tasks_created_by_user_id ON collab_tasks (created_by_user_id)'))

    op.execute(DDL("""
        CREATE TABLE IF NOT EXISTS collab_task_edges (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'::uuid REFERENCES tenants(id) ON DELETE RESTRICT,
            drawer_id uuid NOT NULL REFERENCES drawers(id) ON DELETE CASCADE,
            goal_id uuid NOT NULL REFERENCES collab_goals(id) ON DELETE CASCADE,
            from_task_id uuid NOT NULL REFERENCES collab_tasks(id) ON DELETE CASCADE,
            to_task_id uuid NOT NULL REFERENCES collab_tasks(id) ON DELETE CASCADE,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            CONSTRAINT uq_collab_task_edges_from_to UNIQUE (from_task_id, to_task_id),
            CONSTRAINT ck_collab_task_edges_no_self_loop CHECK (from_task_id <> to_task_id)
        )
    """))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_task_edges_tenant_id ON collab_task_edges (tenant_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_task_edges_drawer_id ON collab_task_edges (drawer_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_task_edges_goal_id ON collab_task_edges (goal_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_task_edges_from_task_id ON collab_task_edges (from_task_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_task_edges_to_task_id ON collab_task_edges (to_task_id)'))

    op.execute(DDL("""
        CREATE TABLE IF NOT EXISTS plan_change_proposals (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'::uuid REFERENCES tenants(id) ON DELETE RESTRICT,
            drawer_id uuid NOT NULL REFERENCES drawers(id) ON DELETE CASCADE,
            goal_id uuid NOT NULL REFERENCES collab_goals(id) ON DELETE CASCADE,
            run_id character varying(128),
            idempotency_key character varying(160) NOT NULL,
            summary text NOT NULL,
            changes_json jsonb NOT NULL DEFAULT '[]'::jsonb,
            status character varying(24) NOT NULL DEFAULT 'pending',
            expires_at timestamp with time zone NOT NULL,
            counter_note text NOT NULL DEFAULT '',
            created_by_user_id uuid NOT NULL REFERENCES users(id),
            created_by_agent_token_id uuid,
            delegation_grant_id uuid,
            decided_by_user_id uuid REFERENCES users(id),
            decided_at timestamp with time zone,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            CONSTRAINT uq_plan_change_proposals_tenant_idempotency_key UNIQUE (tenant_id, idempotency_key),
            CONSTRAINT ck_plan_change_proposals_status CHECK (status IN ('pending','approved','counter_proposed','rejected','expired'))
        )
    """))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_plan_change_proposals_tenant_id ON plan_change_proposals (tenant_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_plan_change_proposals_drawer_id ON plan_change_proposals (drawer_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_plan_change_proposals_goal_id ON plan_change_proposals (goal_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_plan_change_proposals_run_id ON plan_change_proposals (run_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_plan_change_proposals_status ON plan_change_proposals (status)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_plan_change_proposals_expires_at ON plan_change_proposals (expires_at)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_plan_change_proposals_created_by_user_id ON plan_change_proposals (created_by_user_id)'))

    op.execute(DDL("""
        CREATE TABLE IF NOT EXISTS space_chat_rooms (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'::uuid REFERENCES tenants(id) ON DELETE RESTRICT,
            drawer_id uuid NOT NULL REFERENCES drawers(id) ON DELETE CASCADE,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            CONSTRAINT uq_space_chat_rooms_drawer_id UNIQUE (drawer_id)
        )
    """))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_space_chat_rooms_tenant_id ON space_chat_rooms (tenant_id)'))

    op.execute(DDL("""
        CREATE TABLE IF NOT EXISTS space_chat_messages (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'::uuid REFERENCES tenants(id) ON DELETE RESTRICT,
            room_id uuid NOT NULL REFERENCES space_chat_rooms(id) ON DELETE CASCADE,
            drawer_id uuid NOT NULL REFERENCES drawers(id) ON DELETE CASCADE,
            sender_type character varying(16) NOT NULL,
            sender_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            sender_agent_token_id uuid,
            msg_type character varying(24) NOT NULL DEFAULT 'text',
            content_text text NOT NULL DEFAULT '',
            reply_to_message_id uuid REFERENCES space_chat_messages(id) ON DELETE SET NULL,
            payload_json jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            CONSTRAINT ck_space_chat_messages_sender_type CHECK (sender_type IN ('user','agent','system')),
            CONSTRAINT ck_space_chat_messages_msg_type CHECK (msg_type IN ('text','asset_ref','ai_command','proposal_card','report_card','system_event'))
        )
    """))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_space_chat_messages_tenant_id ON space_chat_messages (tenant_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_space_chat_messages_room_id ON space_chat_messages (room_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_space_chat_messages_drawer_id ON space_chat_messages (drawer_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_space_chat_messages_sender_user_id ON space_chat_messages (sender_user_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_space_chat_messages_created_at ON space_chat_messages (created_at)'))


def downgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS space_chat_messages'))
    op.execute(DDL('DROP TABLE IF EXISTS space_chat_rooms'))
    op.execute(DDL('DROP TABLE IF EXISTS plan_change_proposals'))
    op.execute(DDL('DROP TABLE IF EXISTS collab_task_edges'))
    op.execute(DDL('DROP TABLE IF EXISTS collab_tasks'))
    op.execute(DDL('DROP TABLE IF EXISTS collab_goals'))
