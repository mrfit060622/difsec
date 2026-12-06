"""add the human decision to difsec.ExecucaoReview, difsec.AcaoAzure and the E6 switches (PLANO-DIFSEC E6)

E6, as defined by the tech lead on 2026-10-24: the decision on a PR is always a human's, taken in
PsyCortex; the rules and the AI only inform it, and DifSec carries the human decision out on Azure
DevOps. Purely additive, safe while the older code is still deployed (it never reads any of this):
- ExecucaoReview.DecisaoHumana / DecididoPor / DecididoEm: three nullable columns;
- AcaoAzure: a new table, one row per action taken on Azure DevOps for a human decision;
- ConfiguracaoReview.PublicarNoAzure and ExecutarDecisaoNoAzure, both 'false' — inserted only when
  the key isn't there yet, never overwriting a value someone already set.

Revision ID: b7c8d9e0f1a2
Revises: f6a7b8c9d0e1
Create Date: 2026-10-24 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy.dialects import mssql
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7c8d9e0f1a2'
down_revision: Union[str, Sequence[str], None] = 'f6a7b8c9d0e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = 'difsec'

# Both off: nothing is posted to a real PR until the tech lead turns them on.
SWITCHES = {'PublicarNoAzure': 'false', 'ExecutarDecisaoNoAzure': 'false'}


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


def upgrade() -> None:
    """Upgrade schema."""
    schema = SCHEMA if _is_mssql() else None

    with op.batch_alter_table('ExecucaoReview', schema=schema) as batch_op:
        batch_op.add_column(sa.Column('DecisaoHumana', sa.String(length=30), nullable=True))
        batch_op.add_column(sa.Column('DecididoPor', sa.Unicode(length=100), nullable=True))
        batch_op.add_column(sa.Column('DecididoEm', _datetime2(), nullable=True))

    op.create_table(
        'AcaoAzure',
        sa.Column('AcaoId', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), sa.Identity(), nullable=False),
        sa.Column('DemandaId', sa.Integer(), nullable=False),
        sa.Column('PrId', sa.String(length=50), nullable=False),
        sa.Column('Tipo', sa.String(length=40), nullable=False),
        sa.Column('Chave', sa.String(length=200), nullable=False),
        sa.Column('Estado', sa.String(length=20), nullable=False),
        sa.Column('Tentativas', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('CommitHash', sa.String(length=40), nullable=True),
        sa.Column('Detalhe', _nvarchar_max(), nullable=True),
        sa.Column('CriadaEm', _datetime2(), nullable=False, server_default=_now()),
        sa.Column('AtualizadaEm', _datetime2(), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint('AcaoId'),
        sa.CheckConstraint(
            "Estado IN ('pendente','em_andamento','concluida','falhou','bloqueada')", name='CK_AcaoAzure_Estado'
        ),
        schema=schema,
    )
    op.create_index('UX_AcaoAzure_Chave', 'AcaoAzure', ['Chave'], unique=True, schema=schema)
    op.create_index('IX_AcaoAzure_DemandaId', 'AcaoAzure', ['DemandaId'], schema=schema)

    for chave, valor in SWITCHES.items():
        op.execute(sa.text(
            f"INSERT INTO {_table('ConfiguracaoReview')} (Chave, Valor) "
            f"SELECT :chave, :valor WHERE NOT EXISTS (SELECT 1 FROM {_table('ConfiguracaoReview')} WHERE Chave = :chave)"
        ).bindparams(chave=chave, valor=valor))


def downgrade() -> None:
    """Downgrade schema."""
    schema = SCHEMA if _is_mssql() else None
    for chave in SWITCHES:
        op.execute(sa.text(f"DELETE FROM {_table('ConfiguracaoReview')} WHERE Chave = :chave").bindparams(chave=chave))
    op.drop_index('IX_AcaoAzure_DemandaId', table_name='AcaoAzure', schema=schema)
    op.drop_index('UX_AcaoAzure_Chave', table_name='AcaoAzure', schema=schema)
    op.drop_table('AcaoAzure', schema=schema)
    with op.batch_alter_table('ExecucaoReview', schema=schema) as batch_op:
        batch_op.drop_column('DecididoEm')
        batch_op.drop_column('DecididoPor')
        batch_op.drop_column('DecisaoHumana')
