"""add difsec rule catalog tables and seed (PLANO-DIFSEC E2)

docs/PLANO-DIFSEC.md, etapa E2 / Anexo B: difsec.Regra, RegraParametro, RegraSeveridade,
RegraExemplo, RegraHistorico, Supressao, Achado, CacheHunk and ConfiguracaoReview, seeded with
OBR-01 and OBR-02 (ativa), SQL-PROC-001 (aviso) and the ConfiguracaoReview defaults — content in
infrastructure/db/catalog_seed_e2.py. New tables only, nothing existing changes: safe to run
while an older version of the code is still deployed (it never reads these tables).

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-10-22 00:00:00.000000

"""
import json
from typing import Sequence, Union

from alembic import op
from sqlalchemy.dialects import mssql
import sqlalchemy as sa

from psycortex.infrastructure.db import catalog_seed_e2 as seed


# revision identifiers, used by Alembic.
revision: str = 'e5f6a7b8c9d0'
down_revision: Union[str, Sequence[str], None] = 'd4e5f6a7b8c9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = 'difsec'


def _is_mssql() -> bool:
    return op.get_bind().dialect.name == 'mssql'


def _datetime2() -> sa.types.TypeEngine:
    return sa.DateTime().with_variant(mssql.DATETIME2(), 'mssql')


def _nvarchar_max() -> sa.types.TypeEngine:
    # Anexo B's NVARCHAR(MAX), spelled out: left to itself SQLAlchemy may emit the deprecated NTEXT.
    return sa.UnicodeText().with_variant(mssql.NVARCHAR(length='max'), 'mssql')


def _now() -> sa.TextClause:
    return sa.text('SYSUTCDATETIME()') if _is_mssql() else sa.text('CURRENT_TIMESTAMP')


def _ref(schema: str | None, table_column: str) -> str:
    return f'{schema}.{table_column}' if schema else table_column


def _param_value(value) -> str:
    # Anexo B: JSON when the value is a list or a map; the plain text otherwise.
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _insert(table: sa.Table, rows: list[dict]) -> None:
    # Plain INSERTs, not op.bulk_insert: in --sql mode Alembic wraps those in SET IDENTITY_INSERT
    # even for tables without an identity column, which SQL Server rejects.
    for row in rows:
        op.execute(table.insert().values(**row))


def upgrade() -> None:
    """Upgrade schema."""
    schema = SCHEMA if _is_mssql() else None

    regra = op.create_table(
        'Regra',
        sa.Column('RegraId', sa.String(length=30), nullable=False),
        sa.Column('Nome', sa.Unicode(length=200), nullable=False),
        sa.Column('Categoria', sa.String(length=50), nullable=False),
        sa.Column('Tipo', sa.String(length=20), nullable=False),
        sa.Column('Alvo', sa.String(length=100), nullable=False),
        sa.Column('Descricao', _nvarchar_max(), nullable=False),
        sa.Column('Remediacao', _nvarchar_max(), nullable=False),
        sa.Column('Referencia', sa.Unicode(length=400), nullable=True),
        sa.Column('Status', sa.String(length=20), nullable=False),
        sa.Column('Versao', sa.Integer(), nullable=False),
        sa.Column('AtualizadoEm', _datetime2(), nullable=False, server_default=_now()),
        sa.Column('AtualizadoPor', sa.Unicode(length=100), nullable=False),
        sa.PrimaryKeyConstraint('RegraId'),
        sa.CheckConstraint("Tipo IN ('obrigatoria','convencao')", name='CK_Regra_Tipo'),
        sa.CheckConstraint("Status IN ('rascunho','aviso','ativa','inativa')", name='CK_Regra_Status'),
        schema=schema,
    )

    parametro = op.create_table(
        'RegraParametro',
        sa.Column('RegraId', sa.String(length=30), nullable=False),
        sa.Column('Chave', sa.String(length=100), nullable=False),
        sa.Column('Valor', _nvarchar_max(), nullable=False),
        sa.PrimaryKeyConstraint('RegraId', 'Chave'),
        sa.ForeignKeyConstraint(['RegraId'], [_ref(schema, 'Regra.RegraId')]),
        schema=schema,
    )

    severidade = op.create_table(
        'RegraSeveridade',
        sa.Column('RegraId', sa.String(length=30), nullable=False),
        sa.Column('Situacao', sa.String(length=40), nullable=False),
        sa.Column('Severidade', sa.String(length=20), nullable=False),
        sa.PrimaryKeyConstraint('RegraId', 'Situacao'),
        sa.ForeignKeyConstraint(['RegraId'], [_ref(schema, 'Regra.RegraId')]),
        sa.CheckConstraint(
            "Severidade IN ('bloqueante','exige_correcao','aviso','divida','ignorar')", name='CK_RegraSeveridade_Severidade'
        ),
        schema=schema,
    )

    exemplo = op.create_table(
        'RegraExemplo',
        sa.Column('ExemploId', sa.Integer(), sa.Identity(), nullable=False),
        sa.Column('RegraId', sa.String(length=30), nullable=False),
        sa.Column('Tipo', sa.String(length=10), nullable=False),
        sa.Column('Descricao', sa.Unicode(length=200), nullable=False),
        sa.Column('Conteudo', _nvarchar_max(), nullable=False),
        sa.PrimaryKeyConstraint('ExemploId'),
        sa.ForeignKeyConstraint(['RegraId'], [_ref(schema, 'Regra.RegraId')]),
        sa.CheckConstraint("Tipo IN ('certo','errado')", name='CK_RegraExemplo_Tipo'),
        schema=schema,
    )
    op.create_index('IX_RegraExemplo_RegraId', 'RegraExemplo', ['RegraId'], schema=schema)

    op.create_table(
        'RegraHistorico',
        sa.Column('HistoricoId', sa.Integer(), sa.Identity(), nullable=False),
        sa.Column('RegraId', sa.String(length=30), nullable=False),
        sa.Column('Versao', sa.Integer(), nullable=False),
        sa.Column('ConteudoJson', _nvarchar_max(), nullable=False),
        sa.Column('Motivo', sa.Unicode(length=400), nullable=False),
        sa.Column('AlteradoPor', sa.Unicode(length=100), nullable=False),
        sa.Column('AlteradoEm', _datetime2(), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint('HistoricoId'),
        schema=schema,
    )
    op.create_index('IX_RegraHistorico_RegraId', 'RegraHistorico', ['RegraId'], schema=schema)

    op.create_table(
        'Supressao',
        sa.Column('SupressaoId', sa.Integer(), sa.Identity(), nullable=False),
        sa.Column('RegraId', sa.String(length=30), nullable=False),
        sa.Column('Arquivo', sa.Unicode(length=400), nullable=False),
        sa.Column('Elemento', sa.Unicode(length=256), nullable=False),
        sa.Column('Motivo', sa.Unicode(length=400), nullable=False),
        sa.Column('PrId', sa.String(length=50), nullable=False),
        sa.Column('AprovadoPor', sa.Unicode(length=100), nullable=True),
        sa.Column('AprovadoEm', _datetime2(), nullable=True),
        sa.Column('Ativa', sa.Boolean(), nullable=False, server_default=sa.text('1')),
        sa.Column('CriadaEm', _datetime2(), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint('SupressaoId'),
        sa.ForeignKeyConstraint(['RegraId'], [_ref(schema, 'Regra.RegraId')]),
        schema=schema,
    )

    op.create_table(
        'Achado',
        sa.Column('AchadoId', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('ExecucaoId', sa.BigInteger(), nullable=True),
        sa.Column('PrId', sa.String(length=50), nullable=False),
        sa.Column('RegraId', sa.String(length=30), nullable=True),
        sa.Column('RegraVersao', sa.Integer(), nullable=True),
        sa.Column('Origem', sa.String(length=10), nullable=False),
        sa.Column('Arquivo', sa.Unicode(length=400), nullable=False),
        sa.Column('Linha', sa.Integer(), nullable=True),
        sa.Column('Elemento', sa.Unicode(length=256), nullable=True),
        sa.Column('Situacao', sa.String(length=40), nullable=True),
        sa.Column('Severidade', sa.String(length=20), nullable=False),
        sa.Column('Mensagem', _nvarchar_max(), nullable=False),
        sa.Column('Util', sa.Boolean(), nullable=True),
        sa.Column('CriadoEm', _datetime2(), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint('AchadoId'),
        sa.ForeignKeyConstraint(['ExecucaoId'], [_ref(schema, 'ExecucaoReview.ExecucaoId')]),
        sa.CheckConstraint("Origem IN ('regra','ia')", name='CK_Achado_Origem'),
        schema=schema,
    )
    op.create_index('IX_Achado_ExecucaoId', 'Achado', ['ExecucaoId'], schema=schema)

    op.create_table(
        'CacheHunk',
        sa.Column('PrId', sa.String(length=50), nullable=False),
        sa.Column('HashHunk', sa.CHAR(length=64), nullable=False),
        sa.Column('Arquivo', sa.Unicode(length=400), nullable=False),
        sa.Column('RevisadoEm', _datetime2(), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint('PrId', 'HashHunk'),
        schema=schema,
    )

    configuracao = op.create_table(
        'ConfiguracaoReview',
        sa.Column('Chave', sa.String(length=100), nullable=False),
        sa.Column('Valor', _nvarchar_max(), nullable=False),
        sa.PrimaryKeyConstraint('Chave'),
        schema=schema,
    )

    _insert(configuracao, [{'Chave': k, 'Valor': v} for k, v in seed.CONFIGURACAO_REVIEW.items()])
    _insert(regra, [
        {
            'RegraId': r['id'], 'Nome': r['nome'], 'Categoria': r['categoria'], 'Tipo': r['tipo'],
            'Alvo': ','.join(r['alvo']), 'Descricao': r['descricao'], 'Remediacao': r['remediacao'],
            'Referencia': r.get('referencia'), 'Status': r['status'], 'Versao': 1, 'AtualizadoPor': seed.SEED_AUTHOR,
        }
        for r in seed.RULES
    ])
    _insert(parametro, [
        {'RegraId': r['id'], 'Chave': k, 'Valor': _param_value(v)} for r in seed.RULES for k, v in r['parametros'].items()
    ])
    _insert(severidade, [
        {'RegraId': r['id'], 'Situacao': k, 'Severidade': v} for r in seed.RULES for k, v in r['severidade'].items()
    ])
    _insert(exemplo, [
        {'RegraId': r['id'], 'Tipo': e['tipo'], 'Descricao': e['descricao'], 'Conteudo': e['conteudo']}
        for r in seed.RULES for e in r['exemplos']
    ])


def downgrade() -> None:
    """Downgrade schema."""
    schema = SCHEMA if _is_mssql() else None
    op.drop_table('ConfiguracaoReview', schema=schema)
    op.drop_table('CacheHunk', schema=schema)
    op.drop_index('IX_Achado_ExecucaoId', table_name='Achado', schema=schema)
    op.drop_table('Achado', schema=schema)
    op.drop_table('Supressao', schema=schema)
    op.drop_index('IX_RegraHistorico_RegraId', table_name='RegraHistorico', schema=schema)
    op.drop_table('RegraHistorico', schema=schema)
    op.drop_index('IX_RegraExemplo_RegraId', table_name='RegraExemplo', schema=schema)
    op.drop_table('RegraExemplo', schema=schema)
    op.drop_table('RegraSeveridade', schema=schema)
    op.drop_table('RegraParametro', schema=schema)
    op.drop_table('Regra', schema=schema)
