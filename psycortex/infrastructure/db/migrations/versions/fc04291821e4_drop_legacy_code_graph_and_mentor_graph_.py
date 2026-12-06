"""drop legacy code graph and mentor graph tables

Module 08's code_graph_nodes/code_graph_edges and the Mentor's knowledge_graph_edges are replaced
by Graphiti (Neo4j-backed unified memory/knowledge graph — see GraphMemoryPort in
domain/ports.py and docs/decisions/0005-graphiti-unified-memory-and-knowledge-graph.md). All rows
in these tables are fixture/development data; nothing is exported before the drop.

Revision ID: fc04291821e4
Revises: 7c1f2a9d4e6b
Create Date: 2026-08-03 21:29:22.056275

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'fc04291821e4'
down_revision: Union[str, Sequence[str], None] = '7c1f2a9d4e6b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_index(op.f('ix_code_graph_edges_to_node_id'), table_name='code_graph_edges')
    op.drop_index(op.f('ix_code_graph_edges_project_id'), table_name='code_graph_edges')
    op.drop_index(op.f('ix_code_graph_edges_from_node_id'), table_name='code_graph_edges')
    op.drop_table('code_graph_edges')
    op.drop_index(op.f('ix_code_graph_nodes_project_id'), table_name='code_graph_nodes')
    op.drop_table('code_graph_nodes')
    op.drop_index(op.f('ix_knowledge_graph_edges_project_id'), table_name='knowledge_graph_edges')
    op.drop_table('knowledge_graph_edges')


def downgrade() -> None:
    """Downgrade schema."""
    op.create_table(
        'knowledge_graph_edges',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('from_node', sa.String(length=500), nullable=False),
        sa.Column('to_node', sa.String(length=500), nullable=False),
        sa.Column('label', sa.String(length=500), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_knowledge_graph_edges_project_id'), 'knowledge_graph_edges', ['project_id'], unique=False)

    op.create_table(
        'code_graph_nodes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('node_type', sa.String(length=50), nullable=False),
        sa.Column('name', sa.String(length=500), nullable=False),
        sa.Column('path', sa.String(length=1000), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('project_id', 'node_type', 'name', name='uq_code_graph_node_identity'),
    )
    op.create_index(op.f('ix_code_graph_nodes_project_id'), 'code_graph_nodes', ['project_id'], unique=False)

    op.create_table(
        'code_graph_edges',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('from_node_id', sa.Integer(), nullable=False),
        sa.Column('to_node_id', sa.Integer(), nullable=False),
        sa.Column('relation_type', sa.String(length=50), nullable=False),
        sa.Column('evidence', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['from_node_id'], ['code_graph_nodes.id']),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id']),
        sa.ForeignKeyConstraint(['to_node_id'], ['code_graph_nodes.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('project_id', 'from_node_id', 'to_node_id', 'relation_type', name='uq_code_graph_edge_identity'),
    )
    op.create_index(op.f('ix_code_graph_edges_from_node_id'), 'code_graph_edges', ['from_node_id'], unique=False)
    op.create_index(op.f('ix_code_graph_edges_project_id'), 'code_graph_edges', ['project_id'], unique=False)
    op.create_index(op.f('ix_code_graph_edges_to_node_id'), 'code_graph_edges', ['to_node_id'], unique=False)
