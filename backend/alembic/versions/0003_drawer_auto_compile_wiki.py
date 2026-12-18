"""Add auto_compile_wiki flag to drawers

Revision ID: 0003_drawer_auto_compile_wiki
Revises: 0002_add_supports_vision
Create Date: 2026-12-18 13:45:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_drawer_auto_compile_wiki"
down_revision: Union[str, None] = "0002_add_supports_vision"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "drawers",
        sa.Column("auto_compile_wiki", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("drawers", "auto_compile_wiki")
