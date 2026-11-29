"""tla3bny_news: add like_count column

Revision ID: c9e4b7d2a6f1
Revises: z2a3b4c5d6e7
Create Date: 2026-11-18
"""
from alembic import op
import sqlalchemy as sa

revision = 'c9e4b7d2a6f1'
down_revision = 'z2a3b4c5d6e7'
branch_labels = None
depends_on = None


def upgrade():
    # Already there on a database built from scratch: b7c1d2e3f4a5 creates the
    # tla3bny tables from the current models.
    if 'like_count' in {
            c['name'] for c in sa.inspect(op.get_bind()).get_columns('tla3bny_news')}:
        return
    op.add_column('tla3bny_news', sa.Column('like_count', sa.Integer(), nullable=False, server_default='0'))


def downgrade():
    op.drop_column('tla3bny_news', 'like_count')
