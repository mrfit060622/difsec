"""add git diff trigger mode

Purely additive: one new column on projetos (Project.git_diff_trigger_mode) — supports the
git-diff code review workflow's settings-panel display ("manual" vs "webhook", though only
"manual" is actually acted on by anything today). Non-nullable with a server default so every
existing row backfills to "manual" — the behavior every project already had implicitly.

Revision ID: f2b3c4d5e6a7
Revises: e1a2b3c4d5f6
Create Date: 2026-09-12 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f2b3c4d5e6a7'
down_revision: Union[str, Sequence[str], None] = 'e1a2b3c4d5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'projetos',
        sa.Column('modo_gatilho_revisao_git', sa.String(length=20), nullable=False, server_default='manual'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('projetos', 'modo_gatilho_revisao_git')
