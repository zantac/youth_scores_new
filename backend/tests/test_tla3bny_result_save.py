"""Saving a result must not erase what the save didn't mention, nor another
organizer's entries."""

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


def _match(db, s):
    from app.models import Tla3bnyMatch

    db.session.expire_all()
    return db.session.get(Tla3bnyMatch, s["match_id"])


def _ev(db, s, kind, minute):
    return {"event_type": kind, "team_id": _match(db, s).home_team_id,
            "player_id": s["approved_pid"], "minute": minute}


def _kinds(db, s):
    return sorted(e.event_type for e in _match(db, s).events)


def test_saving_an_event_keeps_extra_time_and_penalties(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    et_pens = {"home_score_et": 2, "away_score_et": 2,
               "home_score_pen": 4, "away_score_pen": 3}
    _result(c, s, {"home_score": 1, "away_score": 1, **et_pens})
    r = _result(c, s, {"home_score": 1, "away_score": 1,
                       "events": [_ev(db, s, "yellow", 50)]})
    assert r.status_code == 200
    m = _match(db, s)
    assert {k: getattr(m, k) for k in et_pens} == et_pens


def test_explicit_null_clears_extra_time_and_penalties(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    _result(c, s, {"home_score": 1, "away_score": 1,
                   "home_score_et": 2, "away_score_et": 2,
                   "home_score_pen": 4, "away_score_pen": 3})
    r = _result(c, s, {"home_score_et": None, "away_score_et": None,
                       "home_score_pen": None, "away_score_pen": None})
    assert r.status_code == 200
    m = _match(db, s)
    assert (m.home_score, m.home_score_et, m.home_score_pen) == (1, None, None)


def test_missing_events_key_keeps_events_and_empty_list_clears(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    _result(c, s, {"home_score": 1, "away_score": 0, "events": [_ev(db, s, "goal", 9)]})
    _result(c, s, {"home_score": 2, "away_score": 0})
    assert _kinds(db, s) == ["goal"]
    _result(c, s, {"events": []})
    assert _kinds(db, s) == []


def test_event_without_a_score_does_not_finish_a_scheduled_match(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    r = _result(c, s, {"home_score": None, "away_score": None,
                       "events": [_ev(db, s, "yellow", 1)]})
    assert r.status_code == 200
    m = _match(db, s)
    assert m.status == "scheduled" and m.finished_at is None
    _result(c, s, {"home_score": 0, "away_score": 0})
    assert _match(db, s).status == "completed"


def test_stale_save_is_refused_and_keeps_the_first_organizers_event(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    goal = _ev(db, s, "goal", 10)
    v = _result(c, s, {"home_score": 1, "away_score": 0,
                       "events": [goal]}).get_json()["result_version"]
    first = _result(c, s, {"events": [goal, _ev(db, s, "yellow", 20)],
                           "result_version": v})
    assert first.status_code == 200 and first.get_json()["result_version"] == v + 1

    # The second organizer still holds version v.
    stale = _result(c, s, {"events": [goal, _ev(db, s, "red", 21)],
                           "result_version": v})
    assert stale.status_code == 409 and stale.get_json()["code"] == "stale_result"
    assert _kinds(db, s) == ["goal", "yellow"]

    again = _result(c, s, {"events": [goal, _ev(db, s, "yellow", 20), _ev(db, s, "red", 21)],
                           "result_version": v + 1})
    assert again.status_code == 200
    assert _kinds(db, s) == ["goal", "red", "yellow"]
