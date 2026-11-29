"""Cards shown to a coach are saved and returned with the match's events."""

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


def _add_coaches(db, s):
    from app.models import Tla3bnyCoach, Tla3bnyMatch, Tla3bnyTeam

    m = db.session.get(Tla3bnyMatch, s["match_id"])
    home = db.session.get(Tla3bnyTeam, m.home_team_id)
    other = Tla3bnyTeam(academy_id=home.academy_id,
                        age_category_id=home.age_category_id, name="C")
    db.session.add(other)
    db.session.flush()
    coach = Tla3bnyCoach(team_id=home.id, name="مدرب", name_en="Coach")
    left = Tla3bnyCoach(team_id=home.id, name="Left", end_date=date(2026, 1, 1))
    outsider = Tla3bnyCoach(team_id=other.id, name="Out")
    db.session.add_all([coach, left, outsider])
    db.session.commit()
    return m.home_team_id, m.away_team_id, coach.id, left.id, outsider.id


def _card(team_id, coach_id, **kw):
    return {"event_type": "yellow", "team_id": team_id, "coach_id": coach_id,
            "minute": 30, **kw}


def test_coach_card_is_saved_and_returned(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    home, _, coach, left, _ = _add_coaches(db, s)
    r = _result(c, s, {"home_score": 0, "away_score": 0, "events": [
        _card(home, coach), _card(home, left, event_type="red")]})
    assert r.status_code == 200

    events = c.get(f"/api/tla3bny/matches/{s['match_id']}").get_json()["events"]
    by_coach = {e["coach_id"]: e for e in events}
    assert set(by_coach) == {coach, left}
    e = by_coach[coach]
    assert e["coach_name"] == "مدرب" and e["coach_name_en"] == "Coach"
    assert e["player_id"] is None and e["event_type"] == "yellow"


def test_invalid_coach_events_are_rejected(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    home, away, coach, _, outsider = _add_coaches(db, s)
    for ev in (
        _card(home, coach, event_type="goal"),  # cards only
        _card(home, outsider),  # not in this match
        _card(away, coach),  # wrong side
        _card(home, 999999),  # unknown coach
    ):
        r = _result(c, s, {"home_score": 0, "away_score": 0, "events": [ev]})
        assert r.status_code == 400, ev
