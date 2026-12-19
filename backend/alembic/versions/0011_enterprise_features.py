"""Enterprise features: skill packages, insight rules/runs, asset relays, workstation notes."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0011_enterprise_features'
down_revision = '0010_push_throttle_prefs'
branch_labels = None
depends_on = None


def _tenant_fk(table: str) -> None:
    op.create_foreign_key(f'fk_{table}_tenant_id', table, 'tenants', ['tenant_id'], ['id'], ondelete='RESTRICT')


def upgrade() -> None:
    op.add_column('steward_mounts', sa.Column('workstation_notes_json', postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False))

    op.create_table(
        'skill_packages',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, server_default=sa.text("'00000000-0000-0000-0000-000000000001'::uuid")),
        sa.Column('slug', sa.String(length=120), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('category', sa.String(length=40), nullable=False, server_default='general'),
        sa.Column('summary', sa.String(length=400), nullable=False, server_default=''),
        sa.Column('source_mount_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('steward_mounts.id', ondelete='SET NULL'), nullable=True),
        sa.Column('author_user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('role_preset', sa.String(length=32), nullable=False, server_default='default'),
        sa.Column('role_md_template', sa.Text(), nullable=False, server_default=''),
        sa.Column('skills_json', postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('quick_prompts_json', postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('patrol_templates_json', postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('recommended_model_slot', sa.String(length=32), nullable=False, server_default='text_llm'),
        sa.Column('redaction_report_json', postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('status', sa.String(length=24), nullable=False, server_default='draft'),
        sa.Column('reviewer_user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('review_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('version_num', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('clone_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('tags_json', postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('tenant_id', 'slug', name='uq_skill_package_tenant_slug'),
        sa.CheckConstraint("status IN ('draft','pending_review','published','rejected','archived')", name='ck_skill_package_status'),
    )
    op.create_index('ix_skill_packages_tenant_id', 'skill_packages', ['tenant_id'])
    op.create_index('ix_skill_packages_author_user_id', 'skill_packages', ['author_user_id'])
    op.create_index('ix_skill_packages_tenant_status', 'skill_packages', ['tenant_id', 'status'])
    _tenant_fk('skill_packages')

    op.create_table(
        'insight_rules',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, server_default=sa.text("'00000000-0000-0000-0000-000000000001'::uuid")),
        sa.Column('owner_user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('mount_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('steward_mounts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('trigger_type', sa.String(length=16), nullable=False, server_default='event'),
        sa.Column('event_types_json', postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('cron_expr', sa.String(length=64), nullable=True),
        sa.Column('drawer_ids_json', postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('keywords_json', postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('prompt_instruction', sa.Text(), nullable=False, server_default=''),
        sa.Column('skill_id', sa.String(length=120), nullable=True),
        sa.Column('severity_threshold', sa.String(length=16), nullable=False, server_default='warning'),
        sa.Column('skip_if_empty', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('notify_channels_json', postgresql.JSONB(), nullable=False, server_default=sa.text("'[\"in_app\"]'::jsonb")),
        sa.Column('target_group_binding_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('channel_bindings.id', ondelete='SET NULL'), nullable=True),
        sa.Column('cooldown_minutes', sa.Integer(), nullable=False, server_default='30'),
        sa.Column('daily_max_runs', sa.Integer(), nullable=False, server_default='20'),
        sa.Column('is_enabled', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('last_run_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_finding_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_run_status', sa.String(length=24), nullable=False, server_default='never'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("trigger_type IN ('event','cron')", name='ck_insight_rule_trigger'),
        sa.CheckConstraint("severity_threshold IN ('info','warning','high')", name='ck_insight_rule_severity'),
        sa.CheckConstraint("last_run_status IN ('never','silent','alerted','budget_capped','error')", name='ck_insight_rule_last_status'),
    )
    op.create_index('ix_insight_rules_tenant_id', 'insight_rules', ['tenant_id'])
    op.create_index('ix_insight_rules_owner_user_id', 'insight_rules', ['owner_user_id'])
    op.create_index('ix_insight_rules_mount_id', 'insight_rules', ['mount_id'])
    op.create_index('ix_insight_rules_owner_enabled', 'insight_rules', ['owner_user_id', 'is_enabled'])
    op.create_index('ix_insight_rules_trigger_enabled', 'insight_rules', ['trigger_type', 'is_enabled'])
    _tenant_fk('insight_rules')

    op.create_table(
        'insight_runs',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, server_default=sa.text("'00000000-0000-0000-0000-000000000001'::uuid")),
        sa.Column('rule_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('insight_rules.id', ondelete='CASCADE'), nullable=False),
        sa.Column('mount_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('steward_mounts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('owner_user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('trigger_source', sa.String(length=16), nullable=False, server_default='event'),
        sa.Column('asset_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('asset_nodes.id', ondelete='SET NULL'), nullable=True),
        sa.Column('drawer_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('drawers.id', ondelete='SET NULL'), nullable=True),
        sa.Column('status', sa.String(length=24), nullable=False, server_default='silent'),
        sa.Column('severity', sa.String(length=16), nullable=False, server_default='none'),
        sa.Column('finding_summary', sa.Text(), nullable=False, server_default=''),
        sa.Column('estimated_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("trigger_source IN ('event','cron','manual_test')", name='ck_insight_run_source'),
        sa.CheckConstraint("status IN ('silent','alerted','budget_capped','acl_denied','skipped_privacy','error')", name='ck_insight_run_status'),
        sa.CheckConstraint("severity IN ('none','info','warning','high')", name='ck_insight_run_severity'),
    )
    op.create_index('ix_insight_runs_tenant_id', 'insight_runs', ['tenant_id'])
    op.create_index('ix_insight_runs_rule_id', 'insight_runs', ['rule_id'])
    op.create_index('ix_insight_runs_mount_id', 'insight_runs', ['mount_id'])
    op.create_index('ix_insight_runs_owner_user_id', 'insight_runs', ['owner_user_id'])
    op.create_index('ix_insight_runs_rule_created', 'insight_runs', ['rule_id', 'created_at'])
    _tenant_fk('insight_runs')

    op.create_table(
        'asset_relays',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False, server_default=sa.text("'00000000-0000-0000-0000-000000000001'::uuid")),
        sa.Column('short_code', sa.String(length=12), nullable=False),
        sa.Column('source_asset_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('asset_nodes.id', ondelete='CASCADE'), nullable=False),
        sa.Column('source_version_num', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('origin_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('origin_records.id'), nullable=False),
        sa.Column('source_drawer_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('drawers.id'), nullable=False),
        sa.Column('sender_user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('recipient_user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('target_drawer_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('drawers.id', ondelete='SET NULL'), nullable=True),
        sa.Column('forwarded_asset_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('asset_nodes.id', ondelete='SET NULL'), nullable=True),
        sa.Column('relay_mode', sa.String(length=24), nullable=False, server_default='dept_handoff'),
        sa.Column('risk_level', sa.String(length=16), nullable=False, server_default='low'),
        sa.Column('recommendation_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('status', sa.String(length=24), nullable=False, server_default='sent'),
        sa.Column('feedback_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('share_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('asset_shares.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('responded_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('retracted_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('tenant_id', 'short_code', name='uq_asset_relay_tenant_short_code'),
        sa.CheckConstraint("relay_mode IN ('temp_share','public_promote','dept_handoff')", name='ck_asset_relay_mode'),
        sa.CheckConstraint("risk_level IN ('low','medium','high')", name='ck_asset_relay_risk'),
        sa.CheckConstraint("status IN ('sent','adopted','changes_requested','forwarded','retracted')", name='ck_asset_relay_status'),
    )
    op.create_index('ix_asset_relays_tenant_id', 'asset_relays', ['tenant_id'])
    op.create_index('ix_asset_relays_source_asset_id', 'asset_relays', ['source_asset_id'])
    op.create_index('ix_asset_relays_sender_user_id', 'asset_relays', ['sender_user_id'])
    op.create_index('ix_asset_relays_recipient_user_id', 'asset_relays', ['recipient_user_id'])
    op.create_index('ix_asset_relays_recipient_status', 'asset_relays', ['recipient_user_id', 'status'])
    op.create_index('ix_asset_relays_sender_status', 'asset_relays', ['sender_user_id', 'status'])
    op.create_index('ix_asset_relays_origin_id', 'asset_relays', ['origin_id'])
    _tenant_fk('asset_relays')


def downgrade() -> None:
    for table in ('asset_relays', 'insight_runs', 'insight_rules', 'skill_packages'):
        op.drop_constraint(f'fk_{table}_tenant_id', table, type_='foreignkey')
    op.drop_table('asset_relays')
    op.drop_table('insight_runs')
    op.drop_table('insight_rules')
    op.drop_table('skill_packages')
    op.drop_column('steward_mounts', 'workstation_notes_json')
