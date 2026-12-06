"""add demandas.consultar_repositorio

Per-demand override of whether the pipeline consults the project's configured repository at
all — independent of whether Project.repository_path/github_repo is actually set. See
domain/entities.py:Demand.consult_repository. server_default='1' backfills every existing row
to True, matching the behavior every demand had before this column existed (the repository was
always consulted whenever one was configured).

Revision ID: c5d6e7f8a9b0
Revises: b4c5d6e7f8a9
Create Date: 2026-09-17 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c5d6e7f8a9b0'
down_revision: Union[str, Sequence[str], None] = 'b4c5d6e7f8a9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'demandas',
        sa.Column('consultar_repositorio', sa.Boolean(), nullable=False, server_default='1'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('demandas', 'consultar_repositorio')
