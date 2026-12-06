"""add concorrencia_especialistas to projetos

Plano de Saneamento M10 (2026-10-10): how many specialists' AIProvider calls a single round is
allowed to run concurrently -- see domain/entities.py:Project.specialist_concurrency and
application/specialist_runner.py:execute_jobs_concurrently. Additive, with a server_default (2)
so every pre-existing row gets a value immediately, no backfill pass needed -- safe to run while
an older version of the code is still deployed (that version simply never reads this column).

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-10-10 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, Sequence[str], None] = 'b2c3d4e5f6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'projetos',
        sa.Column('concorrencia_especialistas', sa.Integer(), nullable=False, server_default='2'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('projetos', 'concorrencia_especialistas')
