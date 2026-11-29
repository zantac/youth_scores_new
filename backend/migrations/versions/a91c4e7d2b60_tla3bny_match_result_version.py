"""Add tla3bny_matches.result_version (refuse stale result saves).

Idempotent: guarded by a column-existence check.

Revision ID: a91c4e7d2b60
Revises: f7c3a91e5d20
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = 'a91c4e7d2b60'
down_revision = 'f7c3a91e5d20'
branch_labels = None
depends_on = None

_TABLE = 'tla3bny_matches'


def _has_column() -> bool:
    insp = sa.inspect(op.get_bind())
    return 'result_version' in {c['name'] for c in insp.get_columns(_TABLE)}


def upgrade():
    if not _has_column():
        op.add_column(_TABLE, sa.Column(
            'result_version', sa.Integer(), nullable=False, server_default='0'))


def downgrade():
    if _has_column():
        op.drop_column(_TABLE, 'result_version')
