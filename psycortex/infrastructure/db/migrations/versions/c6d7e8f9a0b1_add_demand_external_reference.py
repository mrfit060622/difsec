"""add referencia_externa/chave_referencia_externa to demandas

Set only for a demand created from an inbound webhook (Azure DevOps PR today — see
application/azure_devops_webhook_service.py). domain/entities.py:Demand.external_reference/
external_reference_key. The key column lets the webhook handler look up an existing demand
before creating a new one, so a redelivered Azure DevOps event never produces a duplicate.

Revision ID: c6d7e8f9a0b1
Revises: b5c6d7e8f9a0
Create Date: 2026-10-04 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c6d7e8f9a0b1'
down_revision: Union[str, Sequence[str], None] = 'b5c6d7e8f9a0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('demandas', sa.Column('referencia_externa', sa.JSON(), nullable=True))
    op.add_column('demandas', sa.Column('chave_referencia_externa', sa.String(length=300), nullable=True))
    op.create_index('ix_demandas_chave_referencia_externa', 'demandas', ['chave_referencia_externa'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_demandas_chave_referencia_externa', table_name='demandas')
    op.drop_column('demandas', 'chave_referencia_externa')
    op.drop_column('demandas', 'referencia_externa')
