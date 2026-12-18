"""Add the competition mascot (تميمة البطولة) to tla3bny competitions.

Revision ID: e6b2d9f1a4c7
Revises: c3e8b1f4d6a2
Create Date: 2026-12-18
"""
from alembic import op
import sqlalchemy as sa

revision = 'e6b2d9f1a4c7'
down_revision = 'c3e8b1f4d6a2'
branch_labels = None
depends_on = None

_TABLE = 'tla3bny_competitions'


def upgrade():
    # Already there on a database built from scratch: b7c1d2e3f4a5 creates the
    # tla3bny tables from the current models.
    have = {c['name'] for c in sa.inspect(op.get_bind()).get_columns(_TABLE)}
    with op.batch_alter_table(_TABLE, schema=None) as batch_op:
        if 'mascot_path' not in have:
            batch_op.add_column(sa.Column('mascot_path', sa.String(length=512), nullable=True))
        if 'mascot_name' not in have:
            batch_op.add_column(sa.Column('mascot_name', sa.String(length=255), nullable=True))


def downgrade():
    with op.batch_alter_table(_TABLE, schema=None) as batch_op:
        batch_op.drop_column('mascot_name')
        batch_op.drop_column('mascot_path')
