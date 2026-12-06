"""add contexto_origem to demandas

Separates what drives routing (description — kept lean) from what informs the AI's analysis for
a correction demand (the origin's prior committee findings). Folding that context into description
made keyword-based routing (specialist_selector.select_specialists) select a much larger
implementer roster than the new diff alone ever would — see application/correction_service.py and
infrastructure/llm/prompt_builder.py. Purely additive: one nullable column.

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-09-19 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b8c9d0e1f2a3'
down_revision: Union[str, Sequence[str], None] = 'a7b8c9d0e1f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('demandas', sa.Column('contexto_origem', sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('demandas', 'contexto_origem')
