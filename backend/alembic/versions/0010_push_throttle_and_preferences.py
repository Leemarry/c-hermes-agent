"""Push throttle policies on channel bindings and user notification preferences."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = '0010_push_throttle_prefs'
down_revision = '0009_feishu_multimount'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('channel_bindings', sa.Column('allow_proactive_broadcast', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('channel_bindings', sa.Column('throttle_window_minutes', sa.Integer(), server_default='30', nullable=False))
    op.add_column('channel_bindings', sa.Column('overflow_policy', sa.String(length=24), server_default='coalesce_digest', nullable=False))
    op.add_column('channel_bindings', sa.Column('quiet_hours_json', JSONB(), nullable=True))
    op.add_column('channel_bindings', sa.Column('urgent_bypass', sa.Boolean(), server_default='true', nullable=False))
    op.create_check_constraint('ck_channel_throttle_window', 'channel_bindings', 'throttle_window_minutes BETWEEN 0 AND 1440')
    op.create_check_constraint('ck_channel_overflow_policy', 'channel_bindings', "overflow_policy IN ('coalesce_digest','drop_silent','allow_all')")

    op.create_table(
        'user_notification_preferences',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('user_id', UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('receive_normal_events', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('forward_to_agent', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('forward_to_feishu_dm', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('muted_drawer_ids_json', JSONB(), server_default='[]', nullable=False),
        sa.Column('throttle_window_minutes', sa.Integer(), server_default='15', nullable=False),
        sa.Column('quiet_hours_json', JSONB(), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'user_id', name='uq_user_notif_pref'),
        sa.CheckConstraint('throttle_window_minutes BETWEEN 0 AND 1440', name='ck_user_pref_throttle_window'),
    )


def downgrade() -> None:
    op.drop_table('user_notification_preferences')
    op.drop_constraint('ck_channel_overflow_policy', 'channel_bindings', type_='check')
    op.drop_constraint('ck_channel_throttle_window', 'channel_bindings', type_='check')
    op.drop_column('channel_bindings', 'urgent_bypass')
    op.drop_column('channel_bindings', 'quiet_hours_json')
    op.drop_column('channel_bindings', 'overflow_policy')
    op.drop_column('channel_bindings', 'throttle_window_minutes')
    op.drop_column('channel_bindings', 'allow_proactive_broadcast')
