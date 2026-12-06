"""add human-approval override fields to decisoes_comite

Lets a human override the blocking verdict of the committee round that sent a demand into
DemandStatus.NEEDS_HUMAN_REVIEW, so application/pipeline_orchestrator.py:resume_after_human_approval
can resume the pipeline (documentation -> knowledge_registration -> mentor) instead of leaving it
stuck forever — see docs/decisions/0023-human-approval-override-for-needs-human-review.md. Purely
additive: three nullable columns, no changes to any existing one.

Revision ID: d1e2f3a4b5c6
Revises: c9d0e1f2a3b4
Create Date: 2026-09-18 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd1e2f3a4b5c6'
down_revision: Union[str, Sequence[str], None] = 'c9d0e1f2a3b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('decisoes_comite', sa.Column('aprovado_por', sa.String(length=255), nullable=True))
    op.add_column('decisoes_comite', sa.Column('justificativa_aprovacao', sa.Text(), nullable=True))
    op.add_column('decisoes_comite', sa.Column('aprovado_em', sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('decisoes_comite', 'aprovado_em')
    op.drop_column('decisoes_comite', 'justificativa_aprovacao')
    op.drop_column('decisoes_comite', 'aprovado_por')
