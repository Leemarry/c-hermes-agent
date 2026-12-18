"""Add supports_vision flag to ai_model_providers

Revision ID: 0002_add_supports_vision
Revises: 0001_initial_schema
Create Date: 2026-12-18 13:20:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_add_supports_vision"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "ai_model_providers",
        sa.Column("supports_vision", sa.Boolean(), nullable=False, server_default="true"),
    )


def downgrade() -> None:
    op.drop_column("ai_model_providers", "supports_vision")
