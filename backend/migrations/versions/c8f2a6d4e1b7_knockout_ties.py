"""Knockout tree: knockout_ties, knockout_rounds, and matches.tie_id / leg.

A tie (مواجهة) is one box of the tree, played over one or two legs; its sides
are a fixed team or the winner / loser of an earlier tie. Matches link back to
their tie. See app/models/knockout.py and app/services/knockout.py.

Chained after b4e7c1a9d3f2 (club short name) so the graph keeps its two heads.

Idempotent: guarded by table / column checks.

Revision ID: c8f2a6d4e1b7
Revises: b4e7c1a9d3f2
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa

revision = 'c8f2a6d4e1b7'
down_revision = 'b4e7c1a9d3f2'
branch_labels = None
depends_on = None

def _insp():
    return sa.inspect(op.get_bind())


def _has_table(table: str) -> bool:
    return table in _insp().get_table_names()


def _has_column(table: str, column: str) -> bool:
    return column in {c['name'] for c in _insp().get_columns(table)}


def upgrade():
    if not _has_table('knockout_ties'):
        op.create_table(
            'knockout_ties',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('stage_id', sa.Integer(), nullable=False),
            sa.Column('number', sa.SmallInteger(), nullable=False),
            sa.Column('round_no', sa.SmallInteger(), nullable=False),
            sa.Column('slot', sa.SmallInteger(), nullable=False),
            sa.Column('legs', sa.SmallInteger(), nullable=False),
            sa.Column('is_third_place', sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column('a_team_id', sa.Integer(), nullable=True),
            sa.Column('a_from_tie_id', sa.Integer(), nullable=True),
            sa.Column('a_takes', sa.Enum('winner', 'loser', native_enum=False, length=8), nullable=True),
            sa.Column('b_team_id', sa.Integer(), nullable=True),
            sa.Column('b_from_tie_id', sa.Integer(), nullable=True),
            sa.Column('b_takes', sa.Enum('winner', 'loser', native_enum=False, length=8), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['stage_id'], ['stages.id'], ondelete='CASCADE',
                                    name=op.f('fk_knockout_ties_stage_id_stages')),
            sa.ForeignKeyConstraint(['a_team_id'], ['teams.id'], ondelete='SET NULL',
                                    name=op.f('fk_knockout_ties_a_team_id_teams')),
            sa.ForeignKeyConstraint(['b_team_id'], ['teams.id'], ondelete='SET NULL',
                                    name=op.f('fk_knockout_ties_b_team_id_teams')),
            sa.ForeignKeyConstraint(['a_from_tie_id'], ['knockout_ties.id'], ondelete='SET NULL',
                                    name=op.f('fk_knockout_ties_a_from_tie_id_knockout_ties')),
            sa.ForeignKeyConstraint(['b_from_tie_id'], ['knockout_ties.id'], ondelete='SET NULL',
                                    name=op.f('fk_knockout_ties_b_from_tie_id_knockout_ties')),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_knockout_ties')),
            sa.UniqueConstraint('stage_id', 'number', name='uq_knockout_tie_number'),
            sa.CheckConstraint('legs IN (1, 2)', name='ck_knockout_tie_legs'),
        )
        op.create_index('ix_knockout_ties_a_from', 'knockout_ties', ['a_from_tie_id'])
        op.create_index('ix_knockout_ties_b_from', 'knockout_ties', ['b_from_tie_id'])

    if not _has_table('knockout_rounds'):
        op.create_table(
            'knockout_rounds',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('stage_id', sa.Integer(), nullable=False),
            sa.Column('round_no', sa.SmallInteger(), nullable=False),
            sa.Column('name_ar', sa.String(length=80), nullable=True),
            sa.Column('name_en', sa.String(length=80), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['stage_id'], ['stages.id'], ondelete='CASCADE',
                                    name=op.f('fk_knockout_rounds_stage_id_stages')),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_knockout_rounds')),
            sa.UniqueConstraint('stage_id', 'round_no', name='uq_knockout_round'),
        )

    if not _has_column('matches', 'tie_id'):
        with op.batch_alter_table('matches') as batch_op:
            batch_op.add_column(sa.Column('tie_id', sa.Integer(), nullable=True))
            batch_op.add_column(sa.Column('leg', sa.SmallInteger(), nullable=True))
            batch_op.create_foreign_key(op.f('fk_matches_tie_id_knockout_ties'),
                                        'knockout_ties', ['tie_id'], ['id'], ondelete='SET NULL')
            batch_op.create_index('ix_matches_tie', ['tie_id'])


def downgrade():
    if _has_column('matches', 'tie_id'):
        with op.batch_alter_table('matches') as batch_op:
            batch_op.drop_index('ix_matches_tie')
            batch_op.drop_constraint(op.f('fk_matches_tie_id_knockout_ties'), type_='foreignkey')
            batch_op.drop_column('leg')
            batch_op.drop_column('tie_id')
    if _has_table('knockout_rounds'):
        op.drop_table('knockout_rounds')
    if _has_table('knockout_ties'):
        op.drop_table('knockout_ties')
