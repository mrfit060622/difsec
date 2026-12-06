"""add arquivos_demanda table

Full-file artifacts a demand changed — domain/entities.py:DemandFileArtifact. Never a diff hunk:
for a pasted-diff demand the complete "depois" text the human supplied at submission; for a
git-diff demand, the file path is known at submission but `conteudo` stays null until
materialize_demand_artifacts fetches it via `git show` once the demand is approved. See
application/demand_artifact_service.py.

Revision ID: a4b5c6d7e8f9
Revises: f3a4b5c6d7e8
Create Date: 2026-09-26 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a4b5c6d7e8f9'
down_revision: Union[str, Sequence[str], None] = 'f3a4b5c6d7e8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'arquivos_demanda',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('demanda_id', sa.Integer(), sa.ForeignKey('demandas.id'), nullable=False),
        sa.Column('caminho_arquivo', sa.String(length=1000), nullable=False),
        sa.Column('origem', sa.String(length=20), nullable=False),
        sa.Column('conteudo', sa.Text(), nullable=True),
        sa.Column('escrito_em', sa.DateTime(), nullable=True),
        sa.Column('criado_em', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_arquivos_demanda_demanda_id', 'arquivos_demanda', ['demanda_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_arquivos_demanda_demanda_id', table_name='arquivos_demanda')
    op.drop_table('arquivos_demanda')
