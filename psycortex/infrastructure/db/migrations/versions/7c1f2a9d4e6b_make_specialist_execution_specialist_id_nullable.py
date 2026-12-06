"""make specialist_executions.specialist_id nullable

Revision ID: 7c1f2a9d4e6b
Revises: a46e3b9b8120
Create Date: 2026-08-01 16:00:00.000000

A SpecialistExecution can now be persisted for a specialist that only exists as an
unpersisted, in-code fallback definition (e.g. the Mentor stage's default fallback when a
project's roster has no "technical-mentor" specialist) — see
psycortex/application/pipeline_orchestrator.py:_DEFAULT_MENTOR. Those executions have no real
specialist_definitions row to reference, so the FK must allow NULL. specialist_key_snapshot /
specialist_role_snapshot already capture what actually ran, independent of this column.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7c1f2a9d4e6b'
down_revision: Union[str, Sequence[str], None] = 'a46e3b9b8120'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('specialist_executions') as batch_op:
        batch_op.alter_column('specialist_id', existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('specialist_executions') as batch_op:
        batch_op.alter_column('specialist_id', existing_type=sa.Integer(), nullable=False)
