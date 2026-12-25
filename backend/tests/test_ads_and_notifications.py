"""Ads run on Cairo dates; results and news are pushed once, to the right stage."""

import os
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_bulk_match_placement import _setup  # noqa: E402

from app.extensions import db  # noqa: E402
from app.services import notifications  # noqa: E402

DONE = {"status": "completed", "home_score": 1, "away_score": 0}


class _Site:
    """A competition with two stages, an editor, and every push recorded."""

    def __init__(self, monkeypatch):
        self.app, self.ctx, self.hdr = _setup()
        self.c = self.app.test_client()
        self.sent = []  # (topic, data)
        self.status = "sent"
        with self.app.app_context():
            from app.models import Stage
            self.comp = db.session.get(Stage, self.ctx["stage1_id"]).competition_id

        def send(topic, title, body, data=None):
            self.sent.append((topic, data))
            return {"status": self.status, "topic": topic}

        class Inline:  # background sends run at once, so the test can see them
            @staticmethod
            def submit(fn):
                fn()

        monkeypatch.setattr(notifications, "send_to_topic", send)
        monkeypatch.setattr(notifications, "_executor", Inline)

    def add(self, stage, **kw):
        from app.models import Match
        with self.app.app_context():
            m = Match(stage_id=self.ctx[stage], home_team_id=self.ctx["home_id"],
                      away_team_id=self.ctx["away_id"], week="7",
                      **{"status": "scheduled", **kw})
            db.session.add(m)
            db.session.commit()
            return m.id

    def save(self, mid, **body):
        return self.c.patch(f"/api/admin/matches/{mid}", json=body, headers=self.hdr)

    def finish(self, mid):
        return self.save(mid, status="completed", home_score=2, away_score=1)

    def notify(self, **body):
        return self.c.post(f"/api/admin/competitions/{self.comp}/notify-round",
                           json={"week": "7", **body}, headers=self.hdr)

    def digests(self):
        return [data for topic, data in self.sent if topic.startswith("comp_")]

    def team_matches(self):
        return {data["id"] for topic, data in self.sent if topic.startswith("team_")}


@pytest.fixture()
def s(monkeypatch):
    return _Site(monkeypatch)


def test_a_round_is_per_stage(s):
    s.add("stage1_id", **DONE)
    s.add("stage1_id")  # still to play, in the other stage
    new = s.add("stage2_id")
    assert s.finish(new).status_code == 200
    assert len(s.digests()) == 1 and s.team_matches() == {new}
    assert s.digests()[0]["url"].endswith(f"&stage={s.ctx['stage2_id']}")


def test_an_unplayed_match_in_the_same_stage_still_holds_it_back(s):
    a, b = s.add("stage1_id"), s.add("stage1_id")
    s.finish(a)
    assert s.sent == []
    s.finish(b)
    assert len(s.digests()) == 1 and s.team_matches() == {a, b}


def test_reopening_and_completing_again_sends_nothing(s):
    mid = s.add("stage1_id")
    s.finish(mid)
    n = len(s.sent)
    assert n
    s.save(mid, status="scheduled")
    s.finish(mid)
    assert len(s.sent) == n


def test_a_match_replayed_later_sends_only_its_own_result(s):
    a, b = s.add("stage1_id"), s.add("stage1_id", status="postponed")
    s.finish(a)
    assert s.team_matches() == {a}
    s.sent.clear()
    s.save(b, status="scheduled")
    s.finish(b)
    assert len(s.digests()) == 1 and s.team_matches() == {b}


def test_manual_skips_matches_without_a_score(s):
    s.add("stage1_id", status="completed")
    assert s.notify().status_code == 400 and s.sent == []
    scored = s.add("stage1_id", **DONE)
    r = s.notify(stage_id=s.ctx["stage1_id"])
    assert r.status_code == 200 and r.get_json()["count"] == 1
    assert s.team_matches() == {scored}


def test_manual_stage_choice_and_the_old_client_default(s):
    first = s.add("stage1_id", **DONE)
    second = s.add("stage2_id", **DONE)
    assert s.notify(stage_id=s.ctx["stage1_id"]).get_json()["count"] == 1
    assert s.team_matches() == {first}
    s.sent.clear()
    assert s.notify().get_json()["count"] == 1  # no stage said: the latest one
    assert s.team_matches() == {second}
    assert s.notify(stage_id=s.ctx["other_stage_id"]).status_code == 400
    assert s.notify(stage_id="x").status_code == 400


def test_manual_failure_is_reported_and_can_be_retried(s):
    mid = s.add("stage1_id", **DONE)
    s.status = "error"
    assert s.notify().status_code == 500
    assert s.team_matches() == set()
    s.status = "sent"
    assert s.notify().status_code == 200 and s.team_matches() == {mid}
    # Sent by hand, so completing it again doesn't send it automatically.
    s.sent.clear()
    s.save(mid, status="scheduled")
    s.finish(mid)
    assert s.sent == []


def test_publishing_a_draft_notifies_once(s):
    def post(**body):
        return s.c.post("/api/admin/news", json=body, headers=s.hdr)

    nid = post(title_ar="خبر", is_published=False).get_json()["id"]
    assert s.sent == []

    def patch(**body):
        return s.c.patch(f"/api/admin/news/{nid}", json=body, headers=s.hdr).get_json()

    patch(title_ar="خبر معدل")
    assert s.sent == []
    assert patch(is_published=True)["notification"]["status"] == "sent"
    assert [topic for topic, _ in s.sent] == ["news"]
    patch(title_ar="x")
    patch(is_published=False)
    patch(is_published=True)
    assert len(s.sent) == 1
    post(title_ar="مباشر")
    assert len(s.sent) == 2


def test_ads_follow_the_cairo_date(s, monkeypatch):
    from app.api import serializers
    from app.models import Ad

    today = date(2026, 11, 30)
    day = timedelta(days=1)
    monkeypatch.setattr(serializers, "today_local", lambda: today)
    with s.app.app_context():
        db.session.add_all([
            Ad(name="last-day", expire_date=today),
            Ad(name="ended", expire_date=today - day),
            Ad(name="starts", start_date=today),
            Ad(name="later", start_date=today + day),
        ])
        db.session.commit()
        ads = {a["name"] for a in serializers.config_blob("http://x")["Ads"]}
    assert ads == {"last-day", "starts"}


def test_today_local_is_cairo(s, monkeypatch):
    from app.services import local_time

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 29, 22, 30, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(local_time, "datetime", Clock)
    with s.app.app_context():
        assert local_time.today_local() == date(2026, 11, 30)


def test_ad_settings_default_then_saved(s):
    from app.api import serializers

    with s.app.app_context():
        assert serializers.config_blob("http://x")["ad_settings"] == {
            "interstitial_gap_minutes": 3, "countdown_seconds": 5}

    r = s.c.put("/api/admin/ad-settings", headers=s.hdr,
                json={"interstitial_gap_minutes": 0, "countdown_seconds": 8})
    assert r.status_code == 200, r.get_json()
    # A key left out keeps its value.
    r = s.c.put("/api/admin/ad-settings", headers=s.hdr,
                json={"interstitial_gap_minutes": 10})
    assert r.get_json()["ad_settings"] == {
        "interstitial_gap_minutes": 10, "countdown_seconds": 8}
    with s.app.app_context():
        assert serializers.config_blob("http://x")["ad_settings"] == {
            "interstitial_gap_minutes": 10, "countdown_seconds": 8}


@pytest.mark.parametrize("body", [
    {"interstitial_gap_minutes": -1},
    {"interstitial_gap_minutes": "x"},
    {"interstitial_gap_minutes": 24 * 60 + 1},
    {"countdown_seconds": 31},
])
def test_ad_settings_rejects_out_of_range(s, body):
    r = s.c.put("/api/admin/ad-settings", headers=s.hdr, json=body)
    assert r.status_code == 400


def test_ad_settings_needs_a_login(s):
    assert s.c.put("/api/admin/ad-settings",
                   json={"interstitial_gap_minutes": 0}).status_code == 401
