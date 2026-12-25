"""One ad's report: Cairo days over a range, both raw and folded events, the
platform/placement split, and the CSV for the advertiser."""

import csv
import io
import os
import sys
from datetime import date, datetime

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
        from app.models import Ad, AdDailyStat, AdEvent
        ad = Ad(name="أكاديمية", start_date=date(2026, 12, 20))
        other = Ad(name="other")
        db.session.add_all([ad, other])
        db.session.flush()
        s.ad, s.other = ad.id, other.id
        ev = lambda when, kind="impression", platform="web", placement="feed", ad_id=ad.id: \
            AdEvent(ad_id=ad_id, kind=kind, platform=platform, placement=placement,
                    created_at=when)
        db.session.add_all([
            ev(datetime(2026, 12, 21, 10)),
            ev(datetime(2026, 12, 21, 11), kind="click"),
            ev(datetime(2026, 12, 21, 12), platform="android", placement="interstitial"),
            # 22:30 UTC on the 22nd is 00:30 on the 23rd in Cairo.
            ev(datetime(2026, 12, 22, 22, 30)),
            ev(datetime(2026, 12, 21, 10), ad_id=other.id),   # another ad: not counted
            ev(datetime(2026, 12, 26, 10)),                   # outside the range
        ])
        # An older day already folded by the rollup.
        db.session.add(AdDailyStat(ad_id=ad.id, day=date(2026, 12, 20),
                                   placement="feed", platform="web",
                                   impressions=5, clicks=1))
        db.session.commit()
    return s


def _get(s, q=""):
    return s.c.get(f"/api/admin/ads/{s.ad}/stats{q}", headers=s.hdr)


def test_default_range_is_the_campaign_so_far(s):
    j = _get(s).get_json()
    assert (j["from"], j["to"]) == ("2026-12-20", "2026-12-25")
    daily = {d["date"]: (d["impressions"], d["clicks"]) for d in j["daily"]}
    assert daily == {"2026-12-20": (5, 1), "2026-12-21": (2, 1), "2026-12-22": (0, 0),
                     "2026-12-23": (1, 0), "2026-12-24": (0, 0), "2026-12-25": (0, 0)}
    assert j["totals"] == {"impressions": 8, "clicks": 2, "ctr": 25.0}
    plat = {r["key"]: (r["impressions"], r["clicks"]) for r in j["by_platform"]}
    assert plat == {"web": (7, 2), "android": (1, 0)}
    place = {r["key"]: r["impressions"] for r in j["by_placement"]}
    assert place == {"feed": 7, "interstitial": 1}


def test_a_chosen_range(s):
    j = _get(s, "?from=2026-12-21&to=2026-12-22").get_json()
    assert [d["date"] for d in j["daily"]] == ["2026-12-21", "2026-12-22"]
    assert j["totals"]["impressions"] == 2


@pytest.mark.parametrize("q", ["?from=bad", "?from=2026-12-22&to=2026-12-21",
                               "?from=2025-01-01&to=2026-12-25"])
def test_bad_ranges_are_refused(s, q):
    assert _get(s, q).status_code == 400


def test_unknown_ad_and_login(s):
    assert s.c.get("/api/admin/ads/9999/stats", headers=s.hdr).status_code == 404
    assert s.c.get(f"/api/admin/ads/{s.ad}/stats").status_code == 401
    assert s.c.get(f"/api/admin/ads/{s.ad}/stats.csv").status_code == 401


def test_csv_for_the_advertiser(s):
    r = s.c.get(f"/api/admin/ads/{s.ad}/stats.csv", headers=s.hdr)
    assert r.status_code == 200
    assert r.mimetype == "text/csv"
    assert f"ad-{s.ad}-2026-12-20-2026-12-25.csv" in r.headers["Content-Disposition"]
    text = r.data.decode("utf-8")
    assert text.startswith("﻿")   # Excel needs it to read Arabic
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    assert rows[0][0] == "أكاديمية"
    assert ["2026-12-21", "2", "1", "50.0"] in rows
    assert ["الإجمالي / Total", "8", "2", "25.0"] in rows
    assert ["الموقع / Website", "7", "2", "28.6"] in rows
