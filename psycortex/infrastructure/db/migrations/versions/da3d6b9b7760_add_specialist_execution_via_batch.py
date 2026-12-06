"""add specialist_execution via_batch

Revision ID: da3d6b9b7760
Revises: d7217ce7bdf2
Create Date: 2026-08-22 16:54:46.393456

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'da3d6b9b7760'
down_revision: Union[str, Sequence[str], None] = 'd7217ce7bdf2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # batch mode: same SQLite-recreate pattern used by migration 65f9d6ed3c09 for this same table.
    with op.batch_alter_table('specialist_executions') as batch_op:
        batch_op.add_column(sa.Column('via_batch', sa.Boolean(), nullable=False, server_default='0'))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('specialist_executions') as batch_op:
        batch_op.drop_column('via_batch')
