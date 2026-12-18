"""Enterprise notifications read state and performance composite indexes

Revision ID: 0004_enterprise_notif_perf
Revises: 0003_drawer_auto_compile_wiki
Create Date: 2026-12-18 14:20:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_enterprise_notif_perf"
down_revision: Union[str, None] = "0003_drawer_auto_compile_wiki"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "event_deliveries",
        sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "event_deliveries",
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_index(
        "ix_event_deliveries_user_read_created",
        "event_deliveries",
        ["recipient_user_id", "is_read", "created_at"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_access_requests_status_created",
        "access_requests",
        ["status", "created_at"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_asset_nodes_drawer_deleted_updated",
        "asset_nodes",
        ["drawer_id", "is_deleted", "updated_at"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_document_chunks_content_trgm",
        "document_chunks",
        ["content_text"],
        postgresql_using="gin",
        postgresql_ops={"content_text": "gin_trgm_ops"},
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_document_chunks_content_trgm", table_name="document_chunks", if_exists=True)
    op.drop_index("ix_asset_nodes_drawer_deleted_updated", table_name="asset_nodes", if_exists=True)
    op.drop_index("ix_access_requests_status_created", table_name="access_requests", if_exists=True)
    op.drop_index("ix_event_deliveries_user_read_created", table_name="event_deliveries", if_exists=True)
    op.drop_column("event_deliveries", "read_at")
    op.drop_column("event_deliveries", "is_read")
