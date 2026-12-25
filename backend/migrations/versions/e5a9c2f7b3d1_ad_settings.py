"""Ad settings: minutes between interstitials and the close countdown.

One row (id=1) that web and Android both read from the config feed, so the
fullscreen ad follows one frequency rule on both. No row means the defaults.

Revision ID: e5a9c2f7b3d1
Revises: c8f2a6d4e1b7
Create Date: 2026-12-25
"""
from alembic import op
import sqlalchemy as sa

revision = 'e5a9c2f7b3d1'
down_revision = 'c8f2a6d4e1b7'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'ad_settings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('interstitial_gap_minutes', sa.Integer(), nullable=False,
                  server_default='3'),
        sa.Column('countdown_seconds', sa.Integer(), nullable=False,
                  server_default='5'),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_ad_settings')),
    )


def downgrade():
    op.drop_table('ad_settings')
