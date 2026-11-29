"""A coach's lineup deadline is measured in the matches' local time, not UTC."""

import os
import tempfile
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


@pytest.mark.parametrize("now, expected", [
    (datetime(2026, 11, 29, 14, 59), 200),  # a minute before the deadline
    (datetime(2026, 11, 29, 15, 1), 409),   # just after it
    (datetime(2026, 11, 29, 16, 30), 409),  # after kick-off
])
def test_lineup_deadline_uses_local_time(client, monkeypatch, now, expected):
    from app.models import Tla3bnyCompetitionAge, Tla3bnyMatch, Tla3bnyUser
    from app.services import tla3bny_auth as auth
    from app.services import tla3bny_reminders

    app, db = client
    s = _seed(db)
    cage = Tla3bnyCompetitionAge.query.first()
    cage.lineup_deadline_minutes = 60
    m = db.session.get(Tla3bnyMatch, s["match_id"])
    m.competition_age_id, m.date, m.time = cage.id, date(2026, 11, 29), "16:00"
    coach = Tla3bnyUser(username="c", role="team", status="active",
                        password_hash="x", team_id=m.home_team_id)
    db.session.add(coach)
    db.session.commit()
    token, team = auth.generate_token(coach), m.home_team_id

    monkeypatch.setattr(tla3bny_reminders, "now_local", lambda: now)
    r = app.test_client().put(
        f"/api/tla3bny/lineups/match/{s['match_id']}/team/{team}",
        json={"slots": []}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == expected


def test_now_local_is_cairo_time(client):
    from zoneinfo import ZoneInfo

    from app.services import tla3bny_reminders

    cairo = datetime.now(ZoneInfo("Africa/Cairo")).replace(tzinfo=None)
    assert abs((tla3bny_reminders.now_local() - cairo).total_seconds()) < 5
