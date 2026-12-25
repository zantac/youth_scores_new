"""Fold old ad events into per-day counts, so ad_events stays small.

ad_events gets a row for every view and tap, and nothing ever removed them.
Events older than RETENTION_DAYS are summed into ad_daily_stats (one row per
Cairo day, ad, placement and platform) and deleted, in one transaction, so the
totals the admin sees don't change.

There is no scheduler on Railway, so the rollup runs when an admin opens the ad
stats, at most once a Cairo day across all workers: the day is kept on the
ad_settings row and checked under a row lock. `flask rollup-ad-events` runs it
by hand.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import AdDailyStat, AdEvent, AdSettings
from app.services.local_time import local_tz, today_local

log = logging.getLogger(__name__)

# Longer than the 30-day chart, which reads raw events only.
RETENTION_DAYS = 90


def utc_hour_bucket(col):
    """'YYYY-MM-DD HH' of a UTC datetime column, in the database's own dialect."""
    if db.session.get_bind().dialect.name == "mysql":
        return sa.func.date_format(col, "%Y-%m-%d %H")
    return sa.func.strftime("%Y-%m-%d %H", col)


def cairo_day_of(hour_bucket) -> date:
    """The Cairo date of a UTC 'YYYY-MM-DD HH' bucket."""
    utc = datetime.strptime(str(hour_bucket), "%Y-%m-%d %H").replace(tzinfo=timezone.utc)
    return utc.astimezone(local_tz()).date()


def cairo_midnight_utc(day: date) -> datetime:
    """Naive UTC time of 00:00 Cairo on `day` (how created_at is stored)."""
    return (datetime.combine(day, datetime.min.time(), local_tz())
            .astimezone(timezone.utc).replace(tzinfo=None))


def rollup(today: date | None = None) -> tuple[int, int]:
    """Fold events from Cairo days before today - RETENTION_DAYS. Whole days
    only, so a day is never split between the two tables. Returns (events
    folded, day rows written). Commits."""
    cutoff = cairo_midnight_utc((today or today_local()) - timedelta(days=RETENTION_DAYS))
    hour = utc_hour_bucket(AdEvent.created_at)
    sums: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])
    folded = 0
    for h, ad_id, kind, placement, platform, n in (
        db.session.query(hour, AdEvent.ad_id, AdEvent.kind, AdEvent.placement,
                         AdEvent.platform, sa.func.count())
        .filter(AdEvent.created_at < cutoff)
        .group_by(hour, AdEvent.ad_id, AdEvent.kind, AdEvent.placement, AdEvent.platform)
    ):
        key = (ad_id, cairo_day_of(h), placement or "", platform or "")
        sums[key][0 if kind == "impression" else 1] += n
        folded += n
    if not sums:
        db.session.commit()
        return 0, 0

    # Add to rows already there (a later run never re-reads deleted events, but
    # this keeps it correct if one ever does).
    days = [k[1] for k in sums]
    existing = {
        (r.ad_id, r.day, r.placement, r.platform): r
        for r in AdDailyStat.query.filter(
            AdDailyStat.ad_id.in_(list({k[0] for k in sums})),
            AdDailyStat.day.between(min(days), max(days)))
    }
    for key, (imp, clk) in sums.items():
        row = existing.get(key)
        if row is None:
            ad_id, day, placement, platform = key
            db.session.add(AdDailyStat(ad_id=ad_id, day=day, placement=placement,
                                       platform=platform, impressions=imp, clicks=clk))
        else:
            row.impressions += imp
            row.clicks += clk
    AdEvent.query.filter(AdEvent.created_at < cutoff).delete(synchronize_session=False)
    db.session.commit()
    return folded, len(sums)


def maybe_rollup() -> None:
    """Run rollup() once per Cairo day. Never raises: the stats page must load
    even if this fails; it is tried again on the next visit."""
    today = today_local()
    try:
        s = (db.session.query(AdSettings).filter_by(id=1)
             .with_for_update().one_or_none())
        if s is None:
            db.session.add(AdSettings(id=1,
                                      interstitial_gap_minutes=AdSettings.DEFAULT_GAP_MINUTES,
                                      countdown_seconds=AdSettings.DEFAULT_COUNTDOWN_SECONDS))
            db.session.commit()  # another worker winning this insert is fine
            s = (db.session.query(AdSettings).filter_by(id=1)
                 .with_for_update().one())
        if s.events_rolled_up_on == today:
            db.session.rollback()  # release the lock
            return
        # Mark the day inside the same transaction: a second worker waits on
        # the lock, then sees today and skips.
        s.events_rolled_up_on = today
        folded, rows = rollup(today)
        if folded:
            log.info("ad rollup: folded %d events into %d day rows", folded, rows)
    except IntegrityError:
        db.session.rollback()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        log.exception("ad rollup failed; will retry on the next stats visit")
