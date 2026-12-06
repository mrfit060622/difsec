"""add deployment module (implantacoes table + projetos.perfil_implantacao)

Módulo de Implantação: a committee-approved demand can be deployed to the project's real
environment following a declarative, human-configured `deployment_profile` (build command, IIS/
Windows Service targets, DB migration+backup) — see domain/entities.py:DeploymentRun and
application/deployment_service.py. Purely additive: one new JSON column (default '{}', meaning
"not configured" — every existing project row backfills to that) and one new table.

Revision ID: a3b4c5d6e7f8
Revises: f2b3c4d5e6a7
Create Date: 2026-09-12 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a3b4c5d6e7f8'
down_revision: Union[str, Sequence[str], None] = 'f2b3c4d5e6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'projetos',
        sa.Column('perfil_implantacao', sa.JSON(), nullable=False, server_default='{}'),
    )
    op.create_table(
        'implantacoes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('projeto_id', sa.Integer(), sa.ForeignKey('projetos.id'), nullable=False),
        sa.Column('demanda_id', sa.Integer(), sa.ForeignKey('demandas.id'), nullable=False),
        sa.Column('acao', sa.String(length=20), nullable=False, server_default='deploy'),
        sa.Column('status', sa.String(length=50), nullable=False, server_default='pending'),
        sa.Column('passos_json', sa.JSON(), nullable=False),
        sa.Column('referencias_backup_json', sa.JSON(), nullable=False),
        sa.Column('revertido_pela_implantacao_id', sa.Integer(), sa.ForeignKey('implantacoes.id'), nullable=True),
        sa.Column('iniciado_em', sa.DateTime(), nullable=True),
        sa.Column('finalizado_em', sa.DateTime(), nullable=True),
        sa.Column('erro', sa.Text(), nullable=True),
        sa.Column('criado_em', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_implantacoes_projeto_id', 'implantacoes', ['projeto_id'])
    op.create_index('ix_implantacoes_demanda_id', 'implantacoes', ['demanda_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_implantacoes_demanda_id', table_name='implantacoes')
    op.drop_index('ix_implantacoes_projeto_id', table_name='implantacoes')
    op.drop_table('implantacoes')
    op.drop_column('projetos', 'perfil_implantacao')
