"""add demandas.nivel_submissor + revisoes_mentor.respondido_por/nivel_respondente

Self-declared analyst identity/level fields (domain/enums.py:AnalystLevel) — a lightweight,
no-login profile (frontend/src/lib/analyst/AnalystProfileContext.tsx), never a real user
account. nivel_submissor tailors Modo Mentor's explanation/quiz difficulty
(build_mentor_review_prompt); respondido_por/nivel_respondente capture who actually answered a
quiz, feeding the new Skills screen (application/mentor_review_service.py:list_skill_summary).
All three nullable — every existing row simply has no analyst attributed, same as before this
migration.

Revision ID: d6e7f8a9b0c1
Revises: c5d6e7f8a9b0
Create Date: 2026-09-17 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd6e7f8a9b0c1'
down_revision: Union[str, Sequence[str], None] = 'c5d6e7f8a9b0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('demandas', sa.Column('nivel_submissor', sa.String(length=50), nullable=True))
    op.add_column('revisoes_mentor', sa.Column('respondido_por', sa.String(length=255), nullable=True))
    op.add_column('revisoes_mentor', sa.Column('nivel_respondente', sa.String(length=50), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('revisoes_mentor', 'nivel_respondente')
    op.drop_column('revisoes_mentor', 'respondido_por')
    op.drop_column('demandas', 'nivel_submissor')
