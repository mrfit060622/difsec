"""add bloqueado/motivo_bloqueio to execucoes_especialistas

Self-reported by an IMPLEMENTER (domain/entities.py:SpecialistExecution.blocked/blocked_reason):
true only when the specialist could not do any real work without something concrete it doesn't
have. application/pipeline_orchestrator.py:run_demand_pipeline checks this across a round's
implementer executions before convening the Committee, so a demand where nothing was actually
done never auto-completes via a content-free unanimous "sem_impacto" verdict.

Revision ID: b5c6d7e8f9a0
Revises: a4b5c6d7e8f9
Create Date: 2026-09-28 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b5c6d7e8f9a0'
down_revision: Union[str, Sequence[str], None] = 'a4b5c6d7e8f9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('execucoes_especialistas', sa.Column('bloqueado', sa.Boolean(), nullable=False, server_default='0'))
    op.add_column('execucoes_especialistas', sa.Column('motivo_bloqueio', sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('execucoes_especialistas', 'motivo_bloqueio')
    op.drop_column('execucoes_especialistas', 'bloqueado')
