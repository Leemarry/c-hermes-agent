"""Create the Drawer Hub v3 schema in an empty PostgreSQL database."""

from pathlib import Path

from alembic import op
from sqlalchemy.schema import DDL

revision = 'v3_initial'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keep the schema frozen independently of the application models.
    schema = Path(__file__).with_suffix('.sql').read_text(encoding='utf-8')
    for statement in schema.strip().split('\n\n'):
        op.execute(DDL(statement.removesuffix(';')))


def downgrade() -> None:
    raise RuntimeError('The v3 baseline cannot be downgraded. Restore to a separate database.')
