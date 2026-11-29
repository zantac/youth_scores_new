"""Results are pushed only when something worth telling changed, match times must be
real, and "today" is the local day."""

import os
import tempfile
import threading
from datetime import date, datetime

import pytest


@pytest.fixture()
def client():
    os.environ.setdefault("FLASK_ENV", "development")
    from app import create_app
    from app.config import DevelopmentConfig
    from app.extensions import db

    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    orig = DevelopmentConfig.SQLALCHEMY_DATABASE_URI
    DevelopmentConfig.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp.name}"
    try:
        app = create_app("development")
        with app.app_context():
            db.create_all()
            yield app, db
            db.session.remove()
            db.engine.dispose()
    finally:
        DevelopmentConfig.SQLALCHEMY_DATABASE_URI = orig
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def _seed(db):
    from app.models import (
        Tla3bnyAcademy, Tla3bnyAgeCategory, Tla3bnyCompetition,
        Tla3bnyCompetitionAge, Tla3bnyCompetitionPlayer, Tla3bnyCompetitionTeam,
        Tla3bnyMatch, Tla3bnyPlayer, Tla3bnySeason, Tla3bnyTeam, Tla3bnyUser,
    )
    from app.services import tla3bny_auth as auth

    age = Tla3bnyAgeCategory(label="2011", sort_order=0)
    season = Tla3bnySeason(name="2026-2027")
    db.session.add_all([age, season])
    db.session.flush()
    ac = Tla3bnyAcademy(name="Ac", status="approved")
    db.session.add(ac)
    db.session.flush()
    a = Tla3bnyTeam(academy_id=ac.id, age_category_id=age.id, name="A")
    b = Tla3bnyTeam(academy_id=ac.id, age_category_id=age.id, name="B")
    db.session.add_all([a, b])
    db.session.flush()
    comp = Tla3bnyCompetition(name="Cup", season_id=season.id, status="active")
    db.session.add(comp)
    db.session.flush()
    db.session.add(Tla3bnyCompetitionAge(competition_id=comp.id, age_category_id=age.id))
    ea = Tla3bnyCompetitionTeam(competition_id=comp.id, team_id=a.id, age_category_id=age.id)
    eb = Tla3bnyCompetitionTeam(competition_id=comp.id, team_id=b.id, age_category_id=age.id)
    db.session.add_all([ea, eb])
    db.session.flush()
    match = Tla3bnyMatch(competition_id=comp.id, age_category_id=age.id,
                         home_team_id=a.id, away_team_id=b.id, status="scheduled")
    # An approved player (eligible for team-of-round) and an unapproved one.
    approved = Tla3bnyPlayer(name="Approved", dob=date(2011, 3, 1))
    unapproved = Tla3bnyPlayer(name="Unapproved", dob=date(2011, 4, 1))
    db.session.add_all([match, approved, unapproved])
    db.session.flush()
    db.session.add(Tla3bnyCompetitionPlayer(
        competition_team_id=ea.id, player_id=approved.id, status="approved"))
    admin = Tla3bnyUser(username="s", role="super_admin", status="active", password_hash="x")
    db.session.add(admin)
    db.session.commit()
    return {
        "comp_id": comp.id, "match_id": match.id, "token": auth.generate_token(admin),
        "approved_pid": approved.id, "unapproved_pid": unapproved.id,
    }


def _result(c, s, body):
    return c.post(f"/api/tla3bny/matches/{s['match_id']}/result",
                  json=body, headers={"Authorization": f"Bearer {s['token']}"})


@pytest.fixture()
def topics(monkeypatch):
    from app.services import notifications as n

    sent = []
    monkeypatch.setattr(n, "send_to_topic",
                        lambda topic, title, body, data=None: sent.append(topic) or {})
    return sent


def _ev(db, s, kind, minute):
    from app.models import Tla3bnyMatch

    home = db.session.get(Tla3bnyMatch, s["match_id"]).home_team_id
    return {"event_type": kind, "team_id": home,
            "player_id": s["approved_pid"], "minute": minute}


def _put(c, s, body):
    return c.put(f"/api/tla3bny/matches/{s['match_id']}", json=body,
                 headers={"Authorization": f"Bearer {s['token']}"})


def _drain(topics):
    out = [t for t in topics if t != "t3_results"]
    topics.clear()
    return out


def test_only_real_changes_are_pushed(client, topics):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    pid = s["approved_pid"]
    goal, card = _ev(db, s, "goal", 10), _ev(db, s, "yellow", 20)

    # Kick-off seeds 0-0: not a result.
    assert _put(c, s, {"status": "live"}).status_code == 200
    assert _drain(topics) == []

    _result(c, s, {"home_score": 1, "away_score": 0, "events": [goal]})
    sent = _drain(topics)
    assert f"t3_comp_{s['comp_id']}" in sent and f"t3_playerfollow_{pid}" in sent

    # A card, or the same goal saved again, announces nothing.
    _result(c, s, {"home_score": 1, "away_score": 0, "events": [goal, card]})
    assert _drain(topics) == []

    # The same player's second goal does.
    _result(c, s, {"home_score": 2, "away_score": 0,
                   "events": [goal, card, _ev(db, s, "goal", 30)]})
    assert f"t3_playerfollow_{pid}" in _drain(topics)

    # The final whistle pushes the result once; re-saving the info doesn't.
    _put(c, s, {"status": "completed"})
    assert f"t3_comp_{s['comp_id']}" in _drain(topics)
    _put(c, s, {"status": "completed", "venue": "X"})
    assert _drain(topics) == []


def test_result_on_a_scheduled_match_is_pushed_once(client, topics):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    _result(c, s, {"home_score": 0, "away_score": 0, "events": []})
    _put(c, s, {"status": "completed"})
    assert _drain(topics).count(f"t3_comp_{s['comp_id']}") == 1


def test_configured_sends_leave_the_request_thread(client, monkeypatch):
    from app.services import notifications as n

    done, seen = threading.Event(), {}

    def fake(topic, title, body, data=None):
        seen["thread"] = threading.current_thread()
        done.set()
        return {}

    monkeypatch.setattr(n, "is_configured", lambda: True)
    monkeypatch.setattr(n, "send_to_topic", fake)
    assert n._send_in_background("t", "a", "b")["status"] == "queued"
    assert done.wait(5) and seen["thread"] is not threading.current_thread()


def test_invalid_times_are_rejected_and_valid_ones_normalised(client):
    from app.models import Tla3bnyMatch

    app, db = client
    c = app.test_client()
    s = _seed(db)
    for bad in ("25:99", "abc", "12", "10:60", "-1:30"):
        assert _put(c, s, {"time": bad}).status_code == 400, bad
    for given, stored in (("9:05", "09:05"), ("16:30:00", "16:30"), ("", None)):
        assert _put(c, s, {"time": given}).status_code == 200
        db.session.expire_all()
        assert db.session.get(Tla3bnyMatch, s["match_id"]).time == stored


def test_a_stored_bad_time_breaks_nothing(client):
    from app.models import Tla3bnyMatch

    app, db = client
    c = app.test_client()
    s = _seed(db)
    m = db.session.get(Tla3bnyMatch, s["match_id"])
    m.time, m.date = "25:99", date(2026, 11, 29)
    m.status, m.home_score, m.away_score = "completed", 1, 0
    age = m.age_category_id
    db.session.commit()
    assert m.match_date == datetime(2026, 11, 29)
    assert c.get(f"/api/tla3bny/standings?competition_id={s['comp_id']}"
                 f"&age_category_id={age}").status_code == 200
    assert c.get(f"/api/tla3bny/matches/{s['match_id']}/calendar.ics").status_code == 200
    # Other edits that carry the old value along still save.
    assert _put(c, s, {"time": "25:99", "venue": "X"}).status_code == 200


def test_home_uses_the_local_day(client, monkeypatch):
    from app.models import Tla3bnyMatch
    from app.services import cache, tla3bny_reminders

    app, db = client
    s = _seed(db)
    db.session.get(Tla3bnyMatch, s["match_id"]).date = date(2026, 11, 30)
    db.session.commit()
    # 00:30 in Cairo is still the 29th in UTC.
    monkeypatch.setattr(tla3bny_reminders, "now_local",
                        lambda: datetime(2026, 11, 30, 0, 30))
    cache.clear()
    home = app.test_client().get("/api/tla3bny/home").get_json()
    cache.clear()
    assert [m["id"] for m in home["today_matches"]] == [s["match_id"]]
