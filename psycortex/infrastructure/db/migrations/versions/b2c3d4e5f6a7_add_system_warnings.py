"""add avisos_sistema table

Plano de Saneamento M6 (2026-10-10): aggregated, append-only record of the non-fatal failures
this codebase swallows on purpose -- see domain/entities.py:SystemWarningEntry. New table, no
change to any existing one -- safe to run while an older version of the code is still deployed
(that version simply never writes or reads this table).

Revision ID: b2c3d4e5f6a7
Revises: a9b8c7d6e5f4
Create Date: 2026-10-10 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b2c3d4e5f6a7'
down_revision: Union[str, Sequence[str], None] = 'a9b8c7d6e5f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'avisos_sistema',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('origem', sa.String(length=200), nullable=False),
        sa.Column('mensagem', sa.Text(), nullable=False),
        sa.Column('projeto_id', sa.Integer(), nullable=True),
        sa.Column('demanda_id', sa.Integer(), nullable=True),
        sa.Column('criado_em', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['projeto_id'], ['projetos.id']),
        sa.ForeignKeyConstraint(['demanda_id'], ['demandas.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_avisos_sistema_projeto_id', 'avisos_sistema', ['projeto_id'])
    op.create_index('ix_avisos_sistema_demanda_id', 'avisos_sistema', ['demanda_id'])
    op.create_index('ix_avisos_sistema_criado_em', 'avisos_sistema', ['criado_em'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_avisos_sistema_criado_em', table_name='avisos_sistema')
    op.drop_index('ix_avisos_sistema_demanda_id', table_name='avisos_sistema')
    op.drop_index('ix_avisos_sistema_projeto_id', table_name='avisos_sistema')
    op.drop_table('avisos_sistema')
