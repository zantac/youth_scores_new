"""Add tla3bny_match_events.coach_id (cards shown to a coach).

Nullable: existing events keep it unset. Idempotent: guarded by a
column-existence check.

Revision ID: f7c3a91e5d20
Revises: b4c5d6e7f8g9
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = 'f7c3a91e5d20'
down_revision = 'b4c5d6e7f8g9'
branch_labels = None
depends_on = None

_TABLE = 'tla3bny_match_events'
_FK = 'fk_tla3bny_match_events_coach_id'


def _has_column() -> bool:
    insp = sa.inspect(op.get_bind())
    return 'coach_id' in {c['name'] for c in insp.get_columns(_TABLE)}


def upgrade():
    if not _has_column():
        # Batch mode: SQLite can't add a column with an inline FK via ALTER.
        with op.batch_alter_table(_TABLE) as batch:
            batch.add_column(sa.Column('coach_id', sa.Integer(), nullable=True))
            batch.create_foreign_key(
                _FK, 'tla3bny_coaches', ['coach_id'], ['id'], ondelete='SET NULL',
            )


def downgrade():
    if _has_column():
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_constraint(_FK, type_='foreignkey')
            batch.drop_column('coach_id')
