"""add mentor review mode (Modo Mentor: project flag + mentor_reviews table)

Purely additive: one new nullable column on an existing table, one new table. No existing
column/table is altered, renamed, or removed — turning `mentor_review_mode_enabled` back off
(or dropping this migration's table) never affects any other read path.

Revision ID: b1f3a9c2d7e4
Revises: da3d6b9b7760
Create Date: 2026-08-25 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b1f3a9c2d7e4'
down_revision: Union[str, Sequence[str], None] = 'da3d6b9b7760'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('projects', sa.Column('mentor_review_mode_enabled', sa.Boolean(), nullable=True, server_default=sa.false()))
    op.create_table(
        'mentor_reviews',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id'), nullable=False),
        sa.Column('demand_id', sa.Integer(), sa.ForeignKey('demands.id'), nullable=False),
        sa.Column('explanation_markdown', sa.Text(), nullable=False),
        sa.Column('quiz_json', sa.JSON(), nullable=False),
        sa.Column('answers_json', sa.JSON(), nullable=True),
        sa.Column('needs_observation', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('answered_at', sa.DateTime(), nullable=True),
        sa.UniqueConstraint('demand_id', name='uq_mentor_review_demand'),
    )
    op.create_index('ix_mentor_reviews_project_id', 'mentor_reviews', ['project_id'])
    op.create_index('ix_mentor_reviews_demand_id', 'mentor_reviews', ['demand_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_mentor_reviews_demand_id', table_name='mentor_reviews')
    op.drop_index('ix_mentor_reviews_project_id', table_name='mentor_reviews')
    op.drop_table('mentor_reviews')
    op.drop_column('projects', 'mentor_review_mode_enabled')
