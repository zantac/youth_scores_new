"""Ad events: anonymous device id, so a device's repeat events are dropped.

Revision ID: f7c3a1e9d2b4
Revises: d1e2f3a4b5c6
Create Date: 2026-12-25
"""
from alembic import op
import sqlalchemy as sa

revision = 'f7c3a1e9d2b4'
down_revision = 'd1e2f3a4b5c6'
branch_labels = None
depends_on = None


def upgrade():
    # Skip if already there (a database whose ad_events was built from the
    # current models), so the deploy never fails on a duplicate column.
    cols = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('ad_events')}
    if 'device_id' in cols:
        return
    with op.batch_alter_table('ad_events') as batch:
        batch.add_column(sa.Column('device_id', sa.String(64), nullable=True))
        batch.create_index('ix_ad_events_device',
                           ['device_id', 'ad_id', 'kind', 'created_at'])


def downgrade():
    with op.batch_alter_table('ad_events') as batch:
        batch.drop_index('ix_ad_events_device')
        batch.drop_column('device_id')
