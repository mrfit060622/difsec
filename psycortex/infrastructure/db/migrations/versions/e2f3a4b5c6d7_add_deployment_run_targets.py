"""add alvos_json to implantacoes

ADR-0034: a deploy run now records exactly which profile-enabled targets (database/iis/
windows_service) a human explicitly chose to touch, instead of the plan always running every
target the project's static deployment_profile has `enabled: true` for. Real incident
(2026-09-22): a SQL-only demand ran IIS steps anyway because the profile happened to have
iis.enabled=true — this column is what lets run_deployment replay the exact selection the human
confirmed rather than re-deriving it from profile flags alone. Nullable: existing rows predate
this field and are never re-executed (a completed run's targets_json is only read for display).

Revision ID: e2f3a4b5c6d7
Revises: d0e1f2a3b4c5
Create Date: 2026-09-22 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e2f3a4b5c6d7'
down_revision: Union[str, Sequence[str], None] = 'd0e1f2a3b4c5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('implantacoes', sa.Column('alvos_json', sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('implantacoes', 'alvos_json')
