"""add specialist_definition model_tier

Revision ID: d7217ce7bdf2
Revises: 65f9d6ed3c09
Create Date: 2026-08-22 16:08:44.674358

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd7217ce7bdf2'
down_revision: Union[str, Sequence[str], None] = '65f9d6ed3c09'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # batch mode: same SQLite-recreate pattern used by migration 65f9d6ed3c09 for a sibling table.
    # server_default backfills every existing row to "standard" — the same value the domain
    # entity's own default produces for a specialist whose frontmatter never set model_tier.
    with op.batch_alter_table('specialist_definitions') as batch_op:
        batch_op.add_column(sa.Column('model_tier', sa.String(length=20), nullable=False, server_default='standard'))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('specialist_definitions') as batch_op:
        batch_op.drop_column('model_tier')
