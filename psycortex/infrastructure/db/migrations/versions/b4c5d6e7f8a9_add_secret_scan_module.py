"""add secret scan module (execucoes_scanner_segredos + achados_scanner_segredos tables)

Módulo Scanner de Segredos: an on-demand, whole-repository, non-LLM sweep for content-level
secrets (infrastructure/context/secret_scanner.py's regex patterns) — the free, instant
counterpart to the LLM-driven Auditor (Módulo 09). Purely additive: two new tables, no changes
to any existing one.

Revision ID: b4c5d6e7f8a9
Revises: a3b4c5d6e7f8
Create Date: 2026-09-12 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b4c5d6e7f8a9'
down_revision: Union[str, Sequence[str], None] = 'a3b4c5d6e7f8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'execucoes_scanner_segredos',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('projeto_id', sa.Integer(), sa.ForeignKey('projetos.id'), nullable=False),
        sa.Column('status', sa.String(length=50), nullable=False, server_default='pending'),
        sa.Column('arquivos_verificados', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('total_achados', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('iniciado_em', sa.DateTime(), nullable=False),
        sa.Column('finalizado_em', sa.DateTime(), nullable=True),
        sa.Column('erro', sa.Text(), nullable=True),
    )
    op.create_index('ix_execucoes_scanner_segredos_projeto_id', 'execucoes_scanner_segredos', ['projeto_id'])

    op.create_table(
        'achados_scanner_segredos',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('execucao_scanner_id', sa.Integer(), sa.ForeignKey('execucoes_scanner_segredos.id'), nullable=False),
        sa.Column('caminho_arquivo', sa.String(length=1000), nullable=False),
        sa.Column('numero_linha', sa.Integer(), nullable=False),
        sa.Column('nome_padrao', sa.String(length=100), nullable=False),
        sa.Column('criado_em', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_achados_scanner_segredos_execucao_scanner_id', 'achados_scanner_segredos', ['execucao_scanner_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_achados_scanner_segredos_execucao_scanner_id', table_name='achados_scanner_segredos')
    op.drop_table('achados_scanner_segredos')
    op.drop_index('ix_execucoes_scanner_segredos_projeto_id', table_name='execucoes_scanner_segredos')
    op.drop_table('execucoes_scanner_segredos')
