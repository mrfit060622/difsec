"""add demanda_origem_id and commit_analisado to demandas

Lets a correction demand point back to the demand whose committee findings it re-checks, and lets
a git-diff review remember which commit it analyzed (the default base of a later correction
review) — see application/correction_service.py. Purely additive: two nullable columns.

Revision ID: a7b8c9d0e1f2
Revises: f4a5b6c7d8e9
Create Date: 2026-09-19 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7b8c9d0e1f2'
down_revision: Union[str, Sequence[str], None] = 'f4a5b6c7d8e9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('demandas') as batch_op:
        batch_op.add_column(sa.Column('demanda_origem_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('commit_analisado', sa.String(length=64), nullable=True))
        batch_op.create_foreign_key('fk_demandas_demanda_origem_id', 'demandas', ['demanda_origem_id'], ['id'])
        batch_op.create_index('ix_demandas_demanda_origem_id', ['demanda_origem_id'])


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('demandas') as batch_op:
        batch_op.drop_index('ix_demandas_demanda_origem_id')
        batch_op.drop_constraint('fk_demandas_demanda_origem_id', type_='foreignkey')
        batch_op.drop_column('commit_analisado')
        batch_op.drop_column('demanda_origem_id')
