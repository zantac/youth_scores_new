"""Add venues.manager_name and venues.manager_whatsapp (booking contact).

Idempotent: guarded by column-existence checks.

Revision ID: 7b3f9a2c1d84
Revises: c4d81f60b7a2
Create Date: 2026-12-03
"""
from alembic import op
import sqlalchemy as sa

revision = '7b3f9a2c1d84'
down_revision = 'c4d81f60b7a2'
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c['name'] for c in insp.get_columns(table)}


def upgrade():
    if not _has_column('venues', 'manager_name'):
        op.add_column('venues', sa.Column('manager_name', sa.String(length=120), nullable=True))
    if not _has_column('venues', 'manager_whatsapp'):
        op.add_column('venues', sa.Column('manager_whatsapp', sa.String(length=20), nullable=True))


def downgrade():
    with op.batch_alter_table('venues') as batch_op:
        if _has_column('venues', 'manager_whatsapp'):
            batch_op.drop_column('manager_whatsapp')
        if _has_column('venues', 'manager_name'):
            batch_op.drop_column('manager_name')
