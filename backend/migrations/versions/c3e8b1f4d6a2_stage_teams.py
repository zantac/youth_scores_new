"""Add stage_teams: the teams taking part in a league or knockout stage
without groups.

Chained after a9c4e2f7b1d3 (missed penalties, PR #553) so the graph keeps its
two heads; merge that one first.

Idempotent: guarded by a table-existence check.

Revision ID: c3e8b1f4d6a2
Revises: a9c4e2f7b1d3
Create Date: 2026-12-18
"""
from alembic import op
import sqlalchemy as sa

revision = 'c3e8b1f4d6a2'
down_revision = 'a9c4e2f7b1d3'
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    return table in sa.inspect(op.get_bind()).get_table_names()


def upgrade():
    if _has_table('stage_teams'):
        return
    op.create_table(
        'stage_teams',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('stage_id', sa.Integer(), nullable=False),
        sa.Column('team_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['stage_id'], ['stages.id'], ondelete='CASCADE',
                                name=op.f('fk_stage_teams_stage_id_stages')),
        sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE',
                                name=op.f('fk_stage_teams_team_id_teams')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_stage_teams')),
        sa.UniqueConstraint('stage_id', 'team_id', name='uq_stage_team'),
    )
    op.create_index('ix_stage_teams_team', 'stage_teams', ['team_id'])


def downgrade():
    if _has_table('stage_teams'):
        op.drop_table('stage_teams')
