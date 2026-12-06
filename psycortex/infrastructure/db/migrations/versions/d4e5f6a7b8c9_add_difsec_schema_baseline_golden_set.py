"""add difsec schema: review baseline and golden set tables (PLANO-DIFSEC E1)

docs/PLANO-DIFSEC.md, etapa E1 / Anexo B: difsec.ExecucaoReview, ExecucaoAgente, GoldenSetCaso,
GoldenSetEsperado, GoldenSetExecucao — plus ExecucaoReview.DemandaId and GoldenSetResultado, see
infrastructure/db/difsec_models.py's docstring for why. New schema and new tables only, no change
to any existing one — safe to run while an older version of the code is still deployed (that
version simply never reads or writes the difsec schema). The catalog tables (Regra, ...) come
with E2's own migration.

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-10-22 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy.dialects import mssql
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd4e5f6a7b8c9'
down_revision: Union[str, Sequence[str], None] = 'c3d4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = 'difsec'


def _datetime2() -> sa.types.TypeEngine:
    return sa.DateTime().with_variant(mssql.DATETIME2(), 'mssql')


def _now() -> sa.TextClause:
    return sa.text('SYSUTCDATETIME()') if _is_mssql() else sa.text('CURRENT_TIMESTAMP')


def _is_mssql() -> bool:
    return op.get_bind().dialect.name == 'mssql'


def upgrade() -> None:
    """Upgrade schema."""
    if _is_mssql():
        # CREATE SCHEMA must be the only statement in its batch — EXEC gives it one.
        op.execute("IF SCHEMA_ID(N'difsec') IS NULL EXEC(N'CREATE SCHEMA difsec')")
    schema = SCHEMA if _is_mssql() else None

    op.create_table(
        'ExecucaoReview',
        sa.Column('ExecucaoId', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('PrId', sa.String(length=50), nullable=False),
        sa.Column('CommitHash', sa.CHAR(length=40), nullable=False),
        sa.Column('NivelRisco', sa.String(length=10), nullable=True),
        sa.Column('Decisao', sa.String(length=30), nullable=False),
        sa.Column('SlaEstourado', sa.Boolean(), nullable=False, server_default=sa.text('0')),
        sa.Column('DuracaoMs', sa.Integer(), nullable=False),
        sa.Column('IniciadoEm', _datetime2(), nullable=False, server_default=_now()),
        sa.Column('DemandaId', sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint('ExecucaoId'),
        sa.ForeignKeyConstraint(['DemandaId'], ['demandas.id']),
        sa.CheckConstraint("NivelRisco IN ('baixo','medio','alto')", name='CK_ExecucaoReview_NivelRisco'),
        sa.CheckConstraint(
            "Decisao IN ('REPROVADA','APROVADA COM COMENTARIOS','APROVADA')", name='CK_ExecucaoReview_Decisao'
        ),
        schema=schema,
    )
    op.create_index('IX_ExecucaoReview_DemandaId', 'ExecucaoReview', ['DemandaId'], schema=schema)

    op.create_table(
        'ExecucaoAgente',
        sa.Column('ExecucaoAgenteId', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('ExecucaoId', sa.BigInteger(), nullable=False),
        sa.Column('Agente', sa.String(length=100), nullable=False),
        sa.Column('Modelo', sa.String(length=100), nullable=False),
        sa.Column('TokensEntrada', sa.Integer(), nullable=False),
        sa.Column('TokensSaida', sa.Integer(), nullable=False),
        sa.Column('DuracaoMs', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('ExecucaoAgenteId'),
        sa.ForeignKeyConstraint(['ExecucaoId'], [f'{SCHEMA}.ExecucaoReview.ExecucaoId' if schema else 'ExecucaoReview.ExecucaoId']),
        schema=schema,
    )
    op.create_index('IX_ExecucaoAgente_ExecucaoId', 'ExecucaoAgente', ['ExecucaoId'], schema=schema)

    op.create_table(
        'GoldenSetCaso',
        sa.Column('CasoId', sa.Integer(), sa.Identity(), nullable=False),
        sa.Column('PrOrigemId', sa.String(length=50), nullable=False),
        sa.Column('CommitBase', sa.CHAR(length=40), nullable=False),
        sa.Column('CommitHead', sa.CHAR(length=40), nullable=False),
        sa.Column('Categoria', sa.String(length=50), nullable=False),
        sa.Column('Descricao', sa.Unicode(length=400), nullable=False),
        sa.PrimaryKeyConstraint('CasoId'),
        schema=schema,
    )

    op.create_table(
        'GoldenSetEsperado',
        sa.Column('EsperadoId', sa.Integer(), sa.Identity(), nullable=False),
        sa.Column('CasoId', sa.Integer(), nullable=False),
        sa.Column('RegraId', sa.String(length=30), nullable=True),
        sa.Column('Arquivo', sa.Unicode(length=400), nullable=False),
        sa.Column('Linha', sa.Integer(), nullable=True),
        sa.Column('Descricao', sa.Unicode(length=400), nullable=False),
        sa.PrimaryKeyConstraint('EsperadoId'),
        sa.ForeignKeyConstraint(['CasoId'], [f'{SCHEMA}.GoldenSetCaso.CasoId' if schema else 'GoldenSetCaso.CasoId']),
        schema=schema,
    )
    op.create_index('IX_GoldenSetEsperado_CasoId', 'GoldenSetEsperado', ['CasoId'], schema=schema)

    op.create_table(
        'GoldenSetExecucao',
        sa.Column('GoldenExecucaoId', sa.Integer(), sa.Identity(), nullable=False),
        sa.Column('VersaoDifSec', sa.String(length=50), nullable=False),
        sa.Column('Recall', sa.Numeric(5, 4), nullable=False),
        sa.Column('Precisao', sa.Numeric(5, 4), nullable=False),
        sa.Column('ExecutadoEm', _datetime2(), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint('GoldenExecucaoId'),
        schema=schema,
    )

    op.create_table(
        'GoldenSetResultado',
        sa.Column('ResultadoId', sa.Integer(), sa.Identity(), nullable=False),
        sa.Column('GoldenExecucaoId', sa.Integer(), nullable=False),
        sa.Column('CasoId', sa.Integer(), nullable=False),
        sa.Column('Modo', sa.String(length=20), nullable=False),
        sa.Column('Esperados', sa.Integer(), nullable=False),
        sa.Column('EsperadosEncontrados', sa.Integer(), nullable=False),
        sa.Column('Reportados', sa.Integer(), nullable=False),
        sa.Column('ReportadosCorretos', sa.Integer(), nullable=False),
        sa.Column('AchadosJson', sa.UnicodeText(), nullable=False),
        sa.Column('ExecucaoId', sa.BigInteger(), nullable=True),
        sa.Column('Erro', sa.UnicodeText(), nullable=True),
        sa.PrimaryKeyConstraint('ResultadoId'),
        sa.ForeignKeyConstraint(
            ['GoldenExecucaoId'],
            [f'{SCHEMA}.GoldenSetExecucao.GoldenExecucaoId' if schema else 'GoldenSetExecucao.GoldenExecucaoId'],
        ),
        sa.ForeignKeyConstraint(['CasoId'], [f'{SCHEMA}.GoldenSetCaso.CasoId' if schema else 'GoldenSetCaso.CasoId']),
        schema=schema,
    )
    op.create_index('IX_GoldenSetResultado_GoldenExecucaoId', 'GoldenSetResultado', ['GoldenExecucaoId'], schema=schema)


def downgrade() -> None:
    """Downgrade schema."""
    schema = SCHEMA if _is_mssql() else None
    op.drop_index('IX_GoldenSetResultado_GoldenExecucaoId', table_name='GoldenSetResultado', schema=schema)
    op.drop_table('GoldenSetResultado', schema=schema)
    op.drop_table('GoldenSetExecucao', schema=schema)
    op.drop_index('IX_GoldenSetEsperado_CasoId', table_name='GoldenSetEsperado', schema=schema)
    op.drop_table('GoldenSetEsperado', schema=schema)
    op.drop_table('GoldenSetCaso', schema=schema)
    op.drop_index('IX_ExecucaoAgente_ExecucaoId', table_name='ExecucaoAgente', schema=schema)
    op.drop_table('ExecucaoAgente', schema=schema)
    op.drop_index('IX_ExecucaoReview_DemandaId', table_name='ExecucaoReview', schema=schema)
    op.drop_table('ExecucaoReview', schema=schema)
    if _is_mssql():
        op.execute("IF SCHEMA_ID(N'difsec') IS NOT NULL AND NOT EXISTS "
                   "(SELECT 1 FROM sys.objects WHERE schema_id = SCHEMA_ID(N'difsec')) DROP SCHEMA difsec")
