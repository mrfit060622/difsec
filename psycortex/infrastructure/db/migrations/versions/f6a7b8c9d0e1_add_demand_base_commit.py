"""add commit_base to demandas (PLANO-DIFSEC E3)

The merge-base a git-diff review compared against — the "versão de destino" E3 classifies each
procedure against (application/diff_analysis_service.py). Purely additive: one nullable column; an
older version of the code never reads it.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-10-23 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f6a7b8c9d0e1'
down_revision: Union[str, Sequence[str], None] = 'e5f6a7b8c9d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('demandas') as batch_op:
        batch_op.add_column(sa.Column('commit_base', sa.String(length=64), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('demandas') as batch_op:
        batch_op.drop_column('commit_base')
