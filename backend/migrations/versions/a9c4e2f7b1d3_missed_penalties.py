"""Record penalties missed during play, in both products.

youthscores: new table match_missed_penalties (a scored penalty stays a
MatchGoal with is_penalty).
tla3bny: a new "missed_penalty" event type (a code value, no schema change)
plus two columns on tla3bny_match_events: penalty_outcome and keeper_id.

Idempotent: b7c1d2e3f4a5 builds the tla3bny tables from the current models,
so on a new database these columns already exist; the youthscores table is
guarded the same way.

Revision ID: a9c4e2f7b1d3
Revises: 7b3f9a2c1d84
Create Date: 2026-12-18
"""
from alembic import op
import sqlalchemy as sa

revision = 'a9c4e2f7b1d3'
down_revision = '7b3f9a2c1d84'
branch_labels = None
depends_on = None

# The name the models' naming convention gives this foreign key, so a database
# built from the models (b7c1d2e3f4a5) and one migrated here agree on it.
_KEEPER_FK = 'fk_tla3bny_match_events_keeper_id_tla3bny_players'


def _insp():
    return sa.inspect(op.get_bind())


def _has_table(table: str) -> bool:
    return table in _insp().get_table_names()


def _has_column(table: str, column: str) -> bool:
    return column in {c['name'] for c in _insp().get_columns(table)}


def upgrade():
    if not _has_table('match_missed_penalties'):
        op.create_table(
            'match_missed_penalties',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('match_id', sa.Integer(), nullable=False),
            sa.Column('team_id', sa.Integer(), nullable=False),
            sa.Column('player_id', sa.Integer(), nullable=False),
            sa.Column('minute', sa.SmallInteger(), nullable=True),
            sa.Column('is_extra_time', sa.Boolean(), nullable=False),
            sa.Column('outcome', sa.Enum('saved', 'off_target', native_enum=False, length=24),
                      nullable=False),
            sa.Column('keeper_id', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['match_id'], ['matches.id'], ondelete='CASCADE',
                                    name=op.f('fk_match_missed_penalties_match_id_matches')),
            sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='RESTRICT',
                                    name=op.f('fk_match_missed_penalties_team_id_teams')),
            sa.ForeignKeyConstraint(['player_id'], ['players.id'], ondelete='RESTRICT',
                                    name=op.f('fk_match_missed_penalties_player_id_players')),
            sa.ForeignKeyConstraint(['keeper_id'], ['players.id'], ondelete='SET NULL',
                                    name=op.f('fk_match_missed_penalties_keeper_id_players')),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_match_missed_penalties')),
        )
        op.create_index('ix_match_missed_pens_match', 'match_missed_penalties', ['match_id'])
        op.create_index('ix_match_missed_pens_player', 'match_missed_penalties', ['player_id'])
        op.create_index('ix_match_missed_pens_keeper', 'match_missed_penalties', ['keeper_id'])

    if _has_table('tla3bny_match_events'):
        need_outcome = not _has_column('tla3bny_match_events', 'penalty_outcome')
        need_keeper = not _has_column('tla3bny_match_events', 'keeper_id')
        if need_outcome or need_keeper:
            # Batch mode: SQLite can only add a foreign key by rebuilding.
            with op.batch_alter_table('tla3bny_match_events') as batch_op:
                if need_outcome:
                    batch_op.add_column(sa.Column('penalty_outcome', sa.String(length=12),
                                                  nullable=True))
                if need_keeper:
                    batch_op.add_column(sa.Column('keeper_id', sa.Integer(), nullable=True))
                    batch_op.create_foreign_key(
                        _KEEPER_FK, 'tla3bny_players',
                        ['keeper_id'], ['id'], ondelete='SET NULL')


def downgrade():
    if _has_table('tla3bny_match_events'):
        with op.batch_alter_table('tla3bny_match_events') as batch_op:
            if _has_column('tla3bny_match_events', 'keeper_id'):
                batch_op.drop_constraint(_KEEPER_FK, type_='foreignkey')
                batch_op.drop_column('keeper_id')
            if _has_column('tla3bny_match_events', 'penalty_outcome'):
                batch_op.drop_column('penalty_outcome')
    if _has_table('match_missed_penalties'):
        op.drop_table('match_missed_penalties')
