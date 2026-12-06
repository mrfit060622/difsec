"""add difsec.FilaRevisaoPr, difsec.CicloPollingPr and the polling configuration (PLANO-DIFSEC E6)

E6 closing (tech lead, 2026-10-24): DifSec finds the team's PRs on Azure DevOps by polling, no
webhooks. Purely additive, safe while the older code is still deployed (it never reads any of it):
- FilaRevisaoPr: one row per team PR and source commit, the review queue;
- CicloPollingPr: one row per polling cycle, the log of the runs;
- ConfiguracaoReview keys, inserted only when missing (never overwriting a value already set):
  EquipeRevisaoPr (the only place the team list lives), PollingPrsAtivo ('false': nothing is
  polled until the tech lead turns it on), IntervaloPollingMinutos (15), ConcorrenciaRevisoesPr
  (2), MinutosEstabilidadeCommit (10) and PollingTravaAte (the cycle lock, empty = free).

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-10-24 00:00:00.000000

"""
import json
from typing import Sequence, Union

from alembic import op
from sqlalchemy.dialects import mssql
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c8d9e0f1a2b3'
down_revision: Union[str, Sequence[str], None] = 'b7c8d9e0f1a2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = 'difsec'

EQUIPE = [
    'dev1@exemplo.com.br',
    'dev2@exemplo.com.br',
    'dev3@exemplo.com.br',
    'dev4@exemplo.com.br',
    'dev5@exemplo.com.br',
    'dev6@exemplo.com.br',
    'dev7@exemplo.com.br',
]

CONFIG = {
    'EquipeRevisaoPr': json.dumps(EQUIPE),
    'PollingPrsAtivo': 'false',
    'IntervaloPollingMinutos': '15',
    'ConcorrenciaRevisoesPr': '2',
    'MinutosEstabilidadeCommit': '10',
    'PollingTravaAte': '',
}


def _is_mssql() -> bool:
    return op.get_bind().dialect.name == 'mssql'


def _datetime2() -> sa.types.TypeEngine:
    return sa.DateTime().with_variant(mssql.DATETIME2(), 'mssql')


def _nvarchar_max() -> sa.types.TypeEngine:
    return sa.UnicodeText().with_variant(mssql.NVARCHAR(length='max'), 'mssql')


def _now() -> sa.TextClause:
    return sa.text('SYSUTCDATETIME()') if _is_mssql() else sa.text('CURRENT_TIMESTAMP')


def _table(name: str) -> str:
    return f'{SCHEMA}.{name}' if _is_mssql() else name


def _bigint() -> sa.types.TypeEngine:
    return sa.BigInteger().with_variant(sa.Integer(), 'sqlite')


def upgrade() -> None:
    """Upgrade schema."""
    schema = SCHEMA if _is_mssql() else None

    op.create_table(
        'FilaRevisaoPr',
        sa.Column('FilaId', _bigint(), sa.Identity(), nullable=False),
        sa.Column('Chave', sa.String(length=400), nullable=False),
        sa.Column('ProjetoSlug', sa.String(length=100), nullable=False),
        sa.Column('Organizacao', sa.Unicode(length=200), nullable=False),
        sa.Column('ProjetoAzure', sa.Unicode(length=200), nullable=False),
        sa.Column('RepositorioId', sa.String(length=64), nullable=False),
        sa.Column('PrNumero', sa.Integer(), nullable=False),
        sa.Column('CommitHash', sa.String(length=40), nullable=False),
        sa.Column('BranchOrigem', sa.Unicode(length=400), nullable=False),
        sa.Column('BranchDestino', sa.Unicode(length=400), nullable=False),
        sa.Column('Criador', sa.Unicode(length=256), nullable=False),
        sa.Column('CriadorId', sa.String(length=64), nullable=True),
        sa.Column('Estado', sa.String(length=20), nullable=False),
        sa.Column('Tentativas', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('DemandaId', sa.Integer(), nullable=True),
        sa.Column('Detalhe', _nvarchar_max(), nullable=True),
        sa.Column('PossuidoAte', _datetime2(), nullable=True),
        sa.Column('PushEm', _datetime2(), nullable=True),
        sa.Column('CriadoEm', _datetime2(), nullable=False, server_default=_now()),
        sa.Column('AtualizadoEm', _datetime2(), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint('FilaId'),
        sa.CheckConstraint(
            "Estado IN ('pendente','em_andamento','concluida','falhou','ignorada','encerrada')", name='CK_FilaRevisaoPr_Estado'
        ),
        schema=schema,
    )
    op.create_index('UX_FilaRevisaoPr_Chave', 'FilaRevisaoPr', ['Chave'], unique=True, schema=schema)
    op.create_index('IX_FilaRevisaoPr_PrNumero', 'FilaRevisaoPr', ['PrNumero'], schema=schema)

    op.create_table(
        'CicloPollingPr',
        sa.Column('CicloId', _bigint(), sa.Identity(), nullable=False),
        sa.Column('IniciadoEm', _datetime2(), nullable=False, server_default=_now()),
        sa.Column('FinalizadoEm', _datetime2(), nullable=True),
        sa.Column('Encontradas', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('Elegiveis', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('Processadas', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('Ignoradas', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('Falhas', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('Aguardando', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('Detalhe', _nvarchar_max(), nullable=True),
        sa.PrimaryKeyConstraint('CicloId'),
        schema=schema,
    )

    for chave, valor in CONFIG.items():
        op.execute(sa.text(
            f"INSERT INTO {_table('ConfiguracaoReview')} (Chave, Valor) "
            f"SELECT :chave, :valor WHERE NOT EXISTS (SELECT 1 FROM {_table('ConfiguracaoReview')} WHERE Chave = :chave)"
        ).bindparams(chave=chave, valor=valor))


def downgrade() -> None:
    """Downgrade schema."""
    schema = SCHEMA if _is_mssql() else None
    for chave in CONFIG:
        op.execute(sa.text(f"DELETE FROM {_table('ConfiguracaoReview')} WHERE Chave = :chave").bindparams(chave=chave))
    op.drop_table('CicloPollingPr', schema=schema)
    op.drop_index('IX_FilaRevisaoPr_PrNumero', table_name='FilaRevisaoPr', schema=schema)
    op.drop_index('UX_FilaRevisaoPr_Chave', table_name='FilaRevisaoPr', schema=schema)
    op.drop_table('FilaRevisaoPr', schema=schema)
