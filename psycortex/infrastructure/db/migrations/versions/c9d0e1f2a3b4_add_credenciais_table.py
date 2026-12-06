"""add credenciais table

Encrypted-at-rest credential storage (infrastructure/db/models.py:CredentialModel) — see
docs/decisions/0022-credential-storage-dpapi-encrypted-database.md. Purely additive: one new
table, no changes to any existing one.

Revision ID: c9d0e1f2a3b4
Revises: e7f8a9b0c1d2
Create Date: 2026-09-18 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c9d0e1f2a3b4'
down_revision: Union[str, Sequence[str], None] = 'e7f8a9b0c1d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'credenciais',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('chave', sa.String(length=100), nullable=False),
        sa.Column('valor_criptografado', sa.LargeBinary(), nullable=False),
        sa.Column('atualizado_em', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_credenciais_chave', 'credenciais', ['chave'], unique=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_credenciais_chave', table_name='credenciais')
    op.drop_table('credenciais')
