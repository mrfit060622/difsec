"""add specialist_execution provider_used

Revision ID: 65f9d6ed3c09
Revises: df1aee6f7ad6
Create Date: 2026-08-22 12:51:18.964754

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '65f9d6ed3c09'
down_revision: Union[str, Sequence[str], None] = 'df1aee6f7ad6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # batch mode: same SQLite-recreate pattern used by migration dfea6d1678dc for this same table.
    with op.batch_alter_table('specialist_executions') as batch_op:
        batch_op.add_column(sa.Column('provider_used', sa.String(length=50), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('specialist_executions') as batch_op:
        batch_op.drop_column('provider_used')
