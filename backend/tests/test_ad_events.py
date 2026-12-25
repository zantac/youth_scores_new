"""Ad events: a device's repeats are dropped; the daily chart uses Cairo days."""

import os
import sys
from datetime import date, datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_bulk_match_placement import _setup  # noqa: E402

from app.extensions import db  # noqa: E402


class _Site:
    def __init__(self):
        self.app, _, self.hdr = _setup()
        self.c = self.app.test_client()


@pytest.fixture
def s():
    return _Site()


def _an_ad(s):
    from app.models import Ad
    with s.app.app_context():
        ad = Ad(name="x")
        db.session.add(ad)
        db.session.commit()
        return ad.id


def _events(s, ad_id):
    from app.models import AdEvent
    with s.app.app_context():
        return AdEvent.query.filter_by(ad_id=ad_id).count()


def test_a_device_repeat_is_not_counted(s):
    ad = _an_ad(s)
    dev = {"device_id": "a-1234567890abcdef", "placement": "feed"}
    hit = lambda kind, body: s.c.post(f"/api/ads/{ad}/{kind}", json=body).get_json()
    assert hit("impression", dev)["counted"] is True
    assert hit("impression", dev)["counted"] is False
    # Another placement, another device, and a click each count on their own.
    assert hit("impression", {**dev, "placement": "interstitial"})["counted"] is True
    assert hit("impression", {**dev, "device_id": "b-1234567890abcdef"})["counted"] is True
    assert hit("click", dev)["counted"] is True
    assert hit("click", dev)["counted"] is False
    # Older clients send no id (or a malformed one): every event is kept.
    assert hit("impression", {"placement": "feed"})["counted"] is True
    assert hit("impression", {"placement": "feed", "device_id": "bad id!"})["counted"] is True
    assert _events(s, ad) == 6


def test_a_repeat_counts_again_after_the_window(s):
    from app.models import AdEvent
    ad = _an_ad(s)
    dev = {"device_id": "a-1234567890abcdef", "placement": "feed"}
    s.c.post(f"/api/ads/{ad}/impression", json=dev)
    with s.app.app_context():
        e = AdEvent.query.filter_by(ad_id=ad).one()
        e.created_at -= timedelta(minutes=31)
        db.session.commit()
    assert s.c.post(f"/api/ads/{ad}/impression", json=dev).get_json()["counted"] is True


def test_daily_stats_use_the_cairo_day(s, monkeypatch):
    from app.api import admin
    from app.models import AdEvent
    ad = _an_ad(s)
    monkeypatch.setattr(admin, "today_local", lambda: date(2026, 12, 25))
    with s.app.app_context():
        # 23:30 UTC on the 24th is 01:30 on the 25th in Cairo (UTC+2 in winter).
        db.session.add(AdEvent(ad_id=ad, kind="impression",
                               created_at=datetime(2026, 12, 24, 23, 30)))
        db.session.add(AdEvent(ad_id=ad, kind="click",
                               created_at=datetime(2026, 12, 24, 21, 30)))
        db.session.commit()
    daily = {d["date"]: d for d in
             s.c.get("/api/admin/ads/stats", headers=s.hdr).get_json()["daily"]}
    assert daily["2026-12-25"] == {"date": "2026-12-25", "impressions": 1, "clicks": 0}
    assert daily["2026-12-24"] == {"date": "2026-12-24", "impressions": 0, "clicks": 1}
    assert len(daily) == 30 and max(daily) == "2026-12-25"
