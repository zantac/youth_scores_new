"""Old ad events are folded into per-day counts without changing any total."""

import os
import sys
from datetime import date, datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_bulk_match_placement import _setup  # noqa: E402

from app.extensions import db  # noqa: E402

TODAY = date(2026, 12, 25)


@pytest.fixture
def s(monkeypatch):
    from app.api import admin
    from app.services import ad_rollup
    monkeypatch.setattr(ad_rollup, "today_local", lambda: TODAY)
    monkeypatch.setattr(admin, "today_local", lambda: TODAY)
    app, _, hdr = _setup()

    class S:
        pass
    s = S()
    s.app, s.hdr, s.c = app, hdr, app.test_client()
    with app.app_context():
        from app.models import Ad
        ad = Ad(name="x")
        db.session.add(ad)
        db.session.commit()
        s.ad = ad.id
    return s


def _add(s, when, kind="impression", placement="feed", platform="web"):
    from app.models import AdEvent
    with s.app.app_context():
        db.session.add(AdEvent(ad_id=s.ad, kind=kind, placement=placement,
                               platform=platform, created_at=when))
        db.session.commit()


def _stats(s):
    return s.c.get("/api/admin/ads/stats", headers=s.hdr).get_json()


def test_folding_keeps_every_total(s):
    from app.models import AdDailyStat, AdEvent
    old = datetime(2026, 8, 1, 10, 0)              # well past 90 days
    _add(s, old)
    _add(s, old)
    _add(s, old, kind="click")
    _add(s, old, placement=None, platform=None)    # an event from before placement existed
    _add(s, datetime(2026, 12, 20, 10, 0))         # recent: stays raw
    from app.services import ad_rollup
    before = _stats_without_rollup(s)
    with s.app.app_context():
        assert ad_rollup.rollup(TODAY) == (4, 2)
        assert AdEvent.query.count() == 1
        rows = {(r.placement, r.platform): (r.impressions, r.clicks)
                for r in AdDailyStat.query.all()}
    assert rows == {("feed", "web"): (2, 1), ("", ""): (1, 0)}
    after = _stats(s)
    assert after["ads"] == before["ads"]
    assert after["by_placement"] == before["by_placement"]


def _stats_without_rollup(s):
    from app.services import ad_rollup
    real = ad_rollup.maybe_rollup
    ad_rollup.maybe_rollup = lambda: None
    try:
        return _stats(s)
    finally:
        ad_rollup.maybe_rollup = real


def test_only_whole_cairo_days_past_the_window_are_folded(s):
    from app.models import AdDailyStat, AdEvent
    from app.services import ad_rollup
    edge = TODAY - timedelta(days=ad_rollup.RETENTION_DAYS)   # 2026-09-26
    # 21:30 UTC on the 25th is 00:30 on the 26th in Cairo (UTC+3 in September):
    # the first day still kept, so it stays raw.
    _add(s, datetime(2026, 9, 25, 21, 30))
    _add(s, datetime(2026, 9, 25, 20, 30))      # 23:30 on the 25th: folded
    with s.app.app_context():
        ad_rollup.rollup(TODAY)
        assert AdEvent.query.count() == 1
        assert [r.day for r in AdDailyStat.query.all()] == [edge - timedelta(days=1)]


def test_stats_visit_rolls_up_once_a_day(s):
    from app.models import AdDailyStat, AdEvent, AdSettings
    _add(s, datetime(2026, 8, 1, 10, 0))
    _stats(s)
    with s.app.app_context():
        assert AdEvent.query.count() == 0
        assert db.session.get(AdSettings, 1).events_rolled_up_on == TODAY
    _add(s, datetime(2026, 8, 2, 10, 0))
    _stats(s)                                   # same day: not run again
    with s.app.app_context():
        assert AdEvent.query.count() == 1
        assert AdDailyStat.query.count() == 1


def test_a_failed_rollup_still_serves_the_stats(s, monkeypatch):
    from app.services import ad_rollup

    def boom(today=None):
        raise RuntimeError("db hiccup")
    monkeypatch.setattr(ad_rollup, "rollup", boom)
    r = s.c.get("/api/admin/ads/stats", headers=s.hdr)
    assert r.status_code == 200


def test_cli_command(s):
    from app.models import AdEvent
    _add(s, datetime(2026, 8, 1, 10, 0))
    out = s.app.test_cli_runner().invoke(args=["rollup-ad-events"]).output
    assert "folded 1 events" in out
    with s.app.app_context():
        assert AdEvent.query.count() == 0
