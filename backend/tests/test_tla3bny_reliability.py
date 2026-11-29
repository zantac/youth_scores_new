"""Bounded cache, atomic likes, and coaches whose records survive a delete."""

import os
import tempfile
from datetime import date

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


def test_cache_is_bounded_and_skips_not_found(monkeypatch):
    from app.services import cache

    monkeypatch.setattr(cache, "MAX_ENTRIES", 10)
    cache.clear()
    for i in range(50):
        cache.get_or_compute(f"missing:{i}", 100, lambda: None)
    assert len(cache._store) == 0
    for i in range(50):
        cache.get_or_compute(f"k{i}", 100 + i, lambda: 1)
    assert len(cache._store) == 10 and "k49" in cache._store

    # Expired entries go first, so a live one isn't evicted for them.
    cache.clear()
    cache.get_or_compute("live", 100, lambda: 1)
    for i in range(9):
        cache.get_or_compute(f"old{i}", -1, lambda: 1)
    cache.get_or_compute("new", 100, lambda: 1)
    assert set(cache._store) == {"live", "new"}
    cache.clear()


def test_likes_count_and_are_limited_per_article(client):
    from app.extensions import limiter
    from app.models import Tla3bnyNews

    app, db = client
    a, b = Tla3bnyNews(title="a"), Tla3bnyNews(title="b")
    db.session.add_all([a, b])
    db.session.commit()
    ids = a.id, b.id
    c = app.test_client()
    limiter.reset()
    codes = [c.post(f"/api/tla3bny/news/{ids[0]}/like").status_code for _ in range(11)]
    assert codes == [200] * 10 + [429]
    r = c.post(f"/api/tla3bny/news/{ids[1]}/like")
    assert r.status_code == 200 and r.get_json()["like_count"] == 1
    db.session.expire_all()
    assert db.session.get(Tla3bnyNews, ids[0]).like_count == 10
    limiter.reset()


def _coach(db, s, **kw):
    from app.models import Tla3bnyCoach, Tla3bnyMatch

    team = db.session.get(Tla3bnyMatch, s["match_id"]).home_team_id
    coach = Tla3bnyCoach(team_id=team, name="Coach Zed", phone="010", **kw)
    db.session.add(coach)
    db.session.commit()
    return team, coach.id


def _delete(app, s, cid):
    return app.test_client().delete(
        f"/api/tla3bny/coaches/{cid}", headers={"Authorization": f"Bearer {s['token']}"})


def test_coach_without_records_is_really_deleted(client):
    from app.models import Tla3bnyCoach

    app, db = client
    s = _seed(db)
    _, cid = _coach(db, s)
    assert _delete(app, s, cid).status_code == 200
    db.session.expire_all()
    assert db.session.get(Tla3bnyCoach, cid) is None


def test_deleting_a_carded_coach_keeps_the_card_but_removes_them_from_the_staff(client):
    from app.models import Tla3bnyCoach

    app, db = client
    s = _seed(db)
    team, cid = _coach(db, s)
    c = app.test_client()
    _result(c, s, {"home_score": 0, "away_score": 0, "events": [
        {"event_type": "red", "team_id": team, "coach_id": cid, "minute": 5}]})
    assert _delete(app, s, cid).status_code == 200

    db.session.expire_all()
    coach = db.session.get(Tla3bnyCoach, cid)
    assert coach.end_date is not None and coach.phone is None
    ev = c.get(f"/api/tla3bny/matches/{s['match_id']}").get_json()["events"][0]
    assert (ev["coach_id"], ev["coach_name"]) == (cid, "Coach Zed")
    assert c.get(f"/api/tla3bny/teams/{team}").get_json()["coaches"] == []
    assert c.get("/api/tla3bny/search?q=Coach+Zed").get_json()["coaches"] == []


def test_deleting_a_punished_coach_keeps_the_punishment(client):
    from app.models import Tla3bnyPunishment

    app, db = client
    s = _seed(db)
    _, cid = _coach(db, s)
    db.session.add(Tla3bnyPunishment(
        competition_id=s["comp_id"], coach_id=cid, punishment_type="fine"))
    db.session.commit()
    assert _delete(app, s, cid).status_code == 200
    db.session.expire_all()
    assert Tla3bnyPunishment.query.filter_by(coach_id=cid).count() == 1
