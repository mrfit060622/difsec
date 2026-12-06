"""add log_acesso_codigo table

Log de auditoria das pesquisas em código-fonte, for traceability: one row per real
repository-read event (Context Engine, git-diff review, Auditor, Secret Scanner) — see
domain/entities.py:CodeAccessLogEntry and application/code_access_log_service.py. Purely
additive: one new table, no changes to any existing one. The manual-diff-paste review flow
never produces a row here — it never touches a repository, only text the analyst pasted.

Revision ID: e7f8a9b0c1d2
Revises: d6e7f8a9b0c1
Create Date: 2026-09-17 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e7f8a9b0c1d2'
down_revision: Union[str, Sequence[str], None] = 'd6e7f8a9b0c1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'log_acesso_codigo',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('projeto_id', sa.Integer(), sa.ForeignKey('projetos.id'), nullable=False),
        sa.Column('origem', sa.String(length=50), nullable=False),
        sa.Column('caminho_repositorio', sa.String(length=1000), nullable=True),
        sa.Column('total_arquivos', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('demanda_id', sa.Integer(), sa.ForeignKey('demandas.id'), nullable=True),
        sa.Column('detalhe', sa.Text(), nullable=True),
        sa.Column('criado_em', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_log_acesso_codigo_projeto_id', 'log_acesso_codigo', ['projeto_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_log_acesso_codigo_projeto_id', table_name='log_acesso_codigo')
    op.drop_table('log_acesso_codigo')
