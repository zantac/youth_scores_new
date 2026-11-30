"""Add matches.result_notified_at and news.notified_at (push each thing once).

Already-published news counts as notified. So do results over two weeks old: they
were pushed at the time, and re-opening one now must not push it again. Newer
results stay unmarked because their round may still be waiting for a match.

Idempotent: guarded by column-existence checks.

Revision ID: c4d81f60b7a2
Revises: a91c4e7d2b60
Create Date: 2026-11-30
"""
from datetime import datetime, timedelta

from alembic import op
import sqlalchemy as sa

revision = 'c4d81f60b7a2'
down_revision = 'a91c4e7d2b60'
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c['name'] for c in insp.get_columns(table)}


def upgrade():
    now = datetime.utcnow()
    if not _has_column('matches', 'result_notified_at'):
        op.add_column('matches', sa.Column('result_notified_at', sa.DateTime(), nullable=True))
        matches = sa.table(
            'matches', sa.column('result_notified_at', sa.DateTime),
            sa.column('match_date', sa.DateTime), sa.column('status', sa.String),
            sa.column('home_score', sa.Integer), sa.column('away_score', sa.Integer))
        op.execute(matches.update().where(
            matches.c.status == 'completed',
            matches.c.home_score.isnot(None), matches.c.away_score.isnot(None),
            matches.c.match_date < now - timedelta(days=14),
        ).values(result_notified_at=now))
    if not _has_column('news', 'notified_at'):
        op.add_column('news', sa.Column('notified_at', sa.DateTime(), nullable=True))
        news = sa.table('news', sa.column('notified_at', sa.DateTime),
                        sa.column('is_published', sa.Boolean))
        op.execute(news.update().where(news.c.is_published == sa.true())
                   .values(notified_at=now))


def downgrade():
    if _has_column('news', 'notified_at'):
        op.drop_column('news', 'notified_at')
    if _has_column('matches', 'result_notified_at'):
        op.drop_column('matches', 'result_notified_at')
