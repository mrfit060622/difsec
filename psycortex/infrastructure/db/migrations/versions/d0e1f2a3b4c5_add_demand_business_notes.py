"""add observacoes_negocio to demandas

Human-authored business context, editable at any time regardless of demand status — e.g. "by
business rule this kind of flag is expected to cover both the main person and a related one".
Distinct from contexto_origem (system-generated, set once at creation): this one a human writes
and can update whenever new business context comes up. See
application/demand_service.py:set_business_notes and docs/decisions/0031. Purely additive: one
nullable column.

Revision ID: d0e1f2a3b4c5
Revises: b8c9d0e1f2a3
Create Date: 2026-09-19 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd0e1f2a3b4c5'
down_revision: Union[str, Sequence[str], None] = 'b8c9d0e1f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('demandas', sa.Column('observacoes_negocio', sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('demandas', 'observacoes_negocio')
