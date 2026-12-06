"""add erro_postagem_evidencia to demandas

Plano de Saneamento M5 (2026-10-10): real incident (demandas #25/#26, 2026-10-08/09) where
azure_devops_integration_service.post_approval_evidence failed with a 401 (invalid PAT) and the
only record of it was a server log line -- the demand itself showed "completed" with nothing
distinguishing it from one whose evidence really did reach the work item. domain/entities.py:
Demand.evidence_post_error. Additive, nullable -- safe to run while an older version of the code
is still deployed (that version simply never writes or reads this column).

Revision ID: a9b8c7d6e5f4
Revises: c6d7e8f9a0b1
Create Date: 2026-10-10 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a9b8c7d6e5f4'
down_revision: Union[str, Sequence[str], None] = 'c6d7e8f9a0b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('demandas', sa.Column('erro_postagem_evidencia', sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('demandas', 'erro_postagem_evidencia')
