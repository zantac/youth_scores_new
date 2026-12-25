"""Ad daily stats: old ad events folded into per-day counts.

ad_events gets one row per view, so events older than the retention window are
moved into ad_daily_stats (one row per Cairo day, ad, placement and platform)
and deleted. Also an index on ad_events.created_at for the date-range reads, and
ad_settings.events_rolled_up_on so only one worker runs the rollup each day.

On the ad_events line (after f7c3a1e9d2b4). depends_on e5a9c2f7b3d1 makes
ad_settings exist first on a new database without merging the two heads.

Revision ID: a3d8e6f1c4b9
Revises: f7c3a1e9d2b4
Create Date: 2026-12-25
"""
from alembic import op
import sqlalchemy as sa

revision = 'a3d8e6f1c4b9'
down_revision = 'f7c3a1e9d2b4'
branch_labels = None
depends_on = 'e5a9c2f7b3d1'


def upgrade():
    insp = sa.inspect(op.get_bind())
    if not insp.has_table('ad_daily_stats'):
        op.create_table(
            'ad_daily_stats',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('ad_id', sa.Integer(), nullable=False),
            sa.Column('day', sa.Date(), nullable=False),
            sa.Column('placement', sa.String(16), nullable=False, server_default=''),
            sa.Column('platform', sa.String(16), nullable=False, server_default=''),
            sa.Column('impressions', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('clicks', sa.Integer(), nullable=False, server_default='0'),
            sa.ForeignKeyConstraint(['ad_id'], ['ads.id'], ondelete='CASCADE',
                                    name=op.f('fk_ad_daily_stats_ad_id_ads')),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_ad_daily_stats')),
            sa.UniqueConstraint('ad_id', 'day', 'placement', 'platform',
                                name='uq_ad_daily_stat'),
        )
        op.create_index('ix_ad_daily_stats_day', 'ad_daily_stats', ['day'])

    if 'ix_ad_events_created' not in {i['name'] for i in insp.get_indexes('ad_events')}:
        op.create_index('ix_ad_events_created', 'ad_events', ['created_at'])

    if 'events_rolled_up_on' not in {c['name'] for c in insp.get_columns('ad_settings')}:
        with op.batch_alter_table('ad_settings') as batch:
            batch.add_column(sa.Column('events_rolled_up_on', sa.Date(), nullable=True))


def downgrade():
    with op.batch_alter_table('ad_settings') as batch:
        batch.drop_column('events_rolled_up_on')
    op.drop_index('ix_ad_events_created', table_name='ad_events')
    op.drop_index('ix_ad_daily_stats_day', table_name='ad_daily_stats')
    op.drop_table('ad_daily_stats')
