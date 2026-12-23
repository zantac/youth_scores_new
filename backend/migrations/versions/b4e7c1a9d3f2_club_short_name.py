"""Add clubs.short_name_ar / short_name_en: a short name the admin types, for
places with little room (the knockout tree). When it is empty the server
trims the club name instead.

Chained after e6b2d9f1a4c7 so the graph keeps its two heads.

Idempotent: guarded by column-existence checks.

Revision ID: b4e7c1a9d3f2
Revises: e6b2d9f1a4c7
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa

revision = 'b4e7c1a9d3f2'
down_revision = 'e6b2d9f1a4c7'
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c['name'] for c in insp.get_columns(table)}


def upgrade():
    if not _has_column('clubs', 'short_name_ar'):
        op.add_column('clubs', sa.Column('short_name_ar', sa.String(length=40), nullable=True))
    if not _has_column('clubs', 'short_name_en'):
        op.add_column('clubs', sa.Column('short_name_en', sa.String(length=40), nullable=True))


def downgrade():
    with op.batch_alter_table('clubs') as batch_op:
        if _has_column('clubs', 'short_name_en'):
            batch_op.drop_column('short_name_en')
        if _has_column('clubs', 'short_name_ar'):
            batch_op.drop_column('short_name_ar')
