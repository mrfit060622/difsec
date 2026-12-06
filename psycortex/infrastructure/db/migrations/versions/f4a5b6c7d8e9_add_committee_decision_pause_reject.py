"""add pause/reject fields to decisoes_comite

Lets a human pause a demand awaiting review (to go apply the committee's recommended action
outside the pipeline before deciding), or reject it outright (the "reprovar" counterpart to the
existing human-approval override in d1e2f3a4b5c6) — see
application/demand_service.py:pause_demand/resume_demand/reject_demand and
domain/enums.py:DemandStatus.PAUSED/REJECTED. Purely additive: five nullable columns, no changes
to any existing one.

Revision ID: f4a5b6c7d8e9
Revises: d1e2f3a4b5c6
Create Date: 2026-09-19 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f4a5b6c7d8e9'
down_revision: Union[str, Sequence[str], None] = 'd1e2f3a4b5c6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('decisoes_comite', sa.Column('pausado_por', sa.String(length=255), nullable=True))
    op.add_column('decisoes_comite', sa.Column('pausado_em', sa.DateTime(), nullable=True))
    op.add_column('decisoes_comite', sa.Column('reprovado_por', sa.String(length=255), nullable=True))
    op.add_column('decisoes_comite', sa.Column('justificativa_reprovacao', sa.Text(), nullable=True))
    op.add_column('decisoes_comite', sa.Column('reprovado_em', sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('decisoes_comite', 'reprovado_em')
    op.drop_column('decisoes_comite', 'justificativa_reprovacao')
    op.drop_column('decisoes_comite', 'reprovado_por')
    op.drop_column('decisoes_comite', 'pausado_em')
    op.drop_column('decisoes_comite', 'pausado_por')
