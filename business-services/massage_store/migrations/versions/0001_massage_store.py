"""Initial massage_store tables (independent from the kernel alembic chain)."""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0001_massage_store'
down_revision = None
branch_labels = None
depends_on = None

TENANT_DEFAULT = "'00000000-0000-0000-0000-000000000001'::uuid"


def _tenant_column():
    # No cross-layer FK: tenants live in Kernel's database, this service owns its own database.
    return sa.Column(
        'tenant_id', postgresql.UUID(as_uuid=True),
        nullable=False, server_default=sa.text(TENANT_DEFAULT),
    )


def _base_columns():
    return [
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        _tenant_column(),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    ]


def upgrade() -> None:
    op.create_table(
        'biz_massage_store',
        *_base_columns(),
        sa.Column('name', sa.String(160), nullable=False),
        sa.Column('address', sa.Text(), nullable=False, server_default=''),
        sa.Column('manager_user_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('drawer_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='active'),
        sa.UniqueConstraint('tenant_id', 'drawer_id', name='uq_biz_massage_store_drawer'),
        sa.CheckConstraint("status IN ('active','inactive')", name='ck_biz_massage_store_status'),
    )
    op.create_index('ix_biz_massage_store_tenant_id', 'biz_massage_store', ['tenant_id'])
    op.create_index('ix_biz_massage_store_manager_user_id', 'biz_massage_store', ['manager_user_id'])
    op.create_index('ix_biz_massage_store_drawer_id', 'biz_massage_store', ['drawer_id'])

    op.create_table(
        'biz_massage_device',
        *_base_columns(),
        sa.Column('store_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('biz_massage_store.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('code', sa.String(64), nullable=False),
        sa.Column('model', sa.String(120), nullable=False, server_default=''),
        sa.Column('serial_no', sa.String(120), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='normal'),
        sa.Column('installed_at', sa.Date(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.UniqueConstraint('tenant_id', 'code', name='uq_biz_massage_device_code'),
        sa.CheckConstraint("status IN ('normal','fault','repairing','disabled')", name='ck_biz_massage_device_status'),
    )
    op.create_index('ix_biz_massage_device_tenant_id', 'biz_massage_device', ['tenant_id'])
    op.create_index('ix_biz_massage_device_store_id', 'biz_massage_device', ['store_id'])

    op.create_table(
        'biz_massage_repair_ticket',
        *_base_columns(),
        sa.Column('device_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('biz_massage_device.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('store_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('biz_massage_store.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('reporter_user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('assignee_user_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('description', sa.Text(), nullable=False, server_default=''),
        sa.Column('photo_asset_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('ai_suggestion', sa.Text(), nullable=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='open'),
        sa.Column('resolution', sa.Text(), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('open','assigned','resolved','closed')", name='ck_biz_massage_repair_ticket_status'),
    )
    op.create_index('ix_biz_massage_repair_ticket_tenant_id', 'biz_massage_repair_ticket', ['tenant_id'])
    op.create_index('ix_biz_massage_repair_ticket_device_id', 'biz_massage_repair_ticket', ['device_id'])
    op.create_index('ix_biz_massage_repair_ticket_store_id', 'biz_massage_repair_ticket', ['store_id'])
    op.create_index('ix_biz_massage_repair_ticket_reporter_user_id', 'biz_massage_repair_ticket', ['reporter_user_id'])
    op.create_index('ix_biz_massage_repair_ticket_assignee_user_id', 'biz_massage_repair_ticket', ['assignee_user_id'])

    op.create_table(
        'biz_massage_inspection',
        *_base_columns(),
        sa.Column('store_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('biz_massage_store.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('inspector_user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('items_json', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('photo_asset_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('passed', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.CheckConstraint("kind IN ('open','close','hygiene','device')", name='ck_biz_massage_inspection_kind'),
    )
    op.create_index('ix_biz_massage_inspection_tenant_id', 'biz_massage_inspection', ['tenant_id'])
    op.create_index('ix_biz_massage_inspection_store_id', 'biz_massage_inspection', ['store_id'])
    op.create_index('ix_biz_massage_inspection_inspector_user_id', 'biz_massage_inspection', ['inspector_user_id'])

    op.create_table(
        'biz_massage_therapist',
        *_base_columns(),
        sa.Column('store_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('biz_massage_store.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('certificates_json', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('hired_at', sa.Date(), nullable=True),
        sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
    )
    op.create_index('ix_biz_massage_therapist_tenant_id', 'biz_massage_therapist', ['tenant_id'])
    op.create_index('ix_biz_massage_therapist_store_id', 'biz_massage_therapist', ['store_id'])
    op.create_index('ix_biz_massage_therapist_user_id', 'biz_massage_therapist', ['user_id'])


def downgrade() -> None:
    op.drop_table('biz_massage_therapist')
    op.drop_table('biz_massage_inspection')
    op.drop_table('biz_massage_repair_ticket')
    op.drop_table('biz_massage_device')
    op.drop_table('biz_massage_store')
