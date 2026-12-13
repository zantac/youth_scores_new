"""Cross-age guests in the award pickers.

A 2017 player who guested in a 2015 match is rostered only in the 2017
sub-competition, so the 2015 award pickers (built from the 2015 rosters) never
listed him. ``GET /competitions/<id>/award-guests`` returns such players, with
the team they played for, and the team-of-the-round save accepts them.
"""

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
        Tla3bnyLineup, Tla3bnyLineupSlot, Tla3bnyMatch, Tla3bnyMatchEvent,
        Tla3bnyPlayer, Tla3bnySeason, Tla3bnyTeam, Tla3bnyUser,
    )
    from app.services import tla3bny_auth as auth

    a15 = Tla3bnyAgeCategory(label="2015", sort_order=0)
    a17 = Tla3bnyAgeCategory(label="2017", sort_order=1)
    season = Tla3bnySeason(name="2026-2027")
    db.session.add_all([a15, a17, season])
    db.session.flush()
    ac = Tla3bnyAcademy(name="Ac", status="approved")
    db.session.add(ac)
    db.session.flush()
    t15 = Tla3bnyTeam(academy_id=ac.id, age_category_id=a15.id, name="Ac 2015")
    t17 = Tla3bnyTeam(academy_id=ac.id, age_category_id=a17.id, name="Ac 2017")
    opp = Tla3bnyTeam(academy_id=ac.id, age_category_id=a15.id, name="Opp 2015")
    db.session.add_all([t15, t17, opp])
    db.session.flush()
    comp = Tla3bnyCompetition(name="Cup", season_id=season.id, status="active")
    other = Tla3bnyCompetition(name="Other", season_id=season.id, status="active")
    db.session.add_all([comp, other])
    db.session.flush()
    c15 = Tla3bnyCompetitionAge(competition_id=comp.id, age_category_id=a15.id)
    c17 = Tla3bnyCompetitionAge(competition_id=comp.id, age_category_id=a17.id)
    db.session.add_all([c15, c17])
    db.session.flush()

    def entry(competition, team, cage, age):
        e = Tla3bnyCompetitionTeam(competition_id=competition.id, team_id=team.id,
                                   competition_age_id=cage.id if cage else None,
                                   age_category_id=age.id)
        db.session.add(e)
        db.session.flush()
        return e

    e15 = entry(comp, t15, c15, a15)
    e17 = entry(comp, t17, c17, a17)
    eopp = entry(comp, opp, c15, a15)
    eother = entry(other, t17, None, a17)

    def player(name, year, *entries):
        p = Tla3bnyPlayer(name=name, dob=date(year, 3, 3))
        db.session.add(p)
        db.session.flush()
        for e in entries:
            db.session.add(Tla3bnyCompetitionPlayer(
                competition_team_id=e.id, player_id=p.id, status="approved"))
        return p

    regular = player("Regular", 2015, e15)
    guest = player("Guest", 2017, e17)              # rostered in 2017, plays 2015
    scorer = player("Scorer", 2017, e17)            # only in an event, no lineup
    stranger = player("Stranger", 2017, eother)     # not approved in this competition

    m = Tla3bnyMatch(competition_id=comp.id, age_category_id=a15.id,
                     competition_age_id=c15.id, home_team_id=t15.id,
                     away_team_id=opp.id, round="R1", status="finished")
    db.session.add(m)
    db.session.flush()
    lu = Tla3bnyLineup(match_id=m.id, team_id=t15.id)
    db.session.add(lu)
    db.session.flush()
    for p in (regular, guest, stranger):
        db.session.add(Tla3bnyLineupSlot(lineup_id=lu.id, player_id=p.id))
    db.session.add(Tla3bnyMatchEvent(match_id=m.id, player_id=scorer.id,
                                     team_id=t15.id, event_type="goal"))

    admin = Tla3bnyUser(username="s", role="super_admin", status="active", password_hash="x")
    db.session.add(admin)
    db.session.commit()
    return {
        "comp_id": comp.id, "c15": c15.id, "c17": c17.id, "t15": t15.id,
        "guest": guest.id, "scorer": scorer.id,
        "token": auth.generate_token(admin),
    }


def _guests(c, s, cage_id, token=True):
    headers = {"Authorization": f"Bearer {s['token']}"} if token else {}
    return c.get(f"/api/tla3bny/competitions/{s['comp_id']}/award-guests"
                 f"?competition_age_id={cage_id}", headers=headers)


def test_guests_are_players_who_played_without_a_roster_spot(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)

    rows = _guests(c, s, s["c15"]).get_json()
    # Rostered players and players not approved in the competition are left out.
    assert {r["player_id"] for r in rows} == {s["guest"], s["scorer"]}
    for r in rows:
        assert r["guest"] is True
        assert r["team_id"] == s["t15"]  # the team he played for, not his home team
        assert r["team_name"] == "Ac 2015"

    # Nobody guested into the 2017 sub-competition.
    assert _guests(c, s, s["c17"]).get_json() == []


def test_guests_need_an_organizer(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    assert _guests(c, s, s["c15"], token=False).status_code == 401


def test_guest_can_be_saved_in_the_team_of_the_round(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    r = c.put(f"/api/tla3bny/competitions/{s['comp_id']}/team-of-round",
              json={"competition_age_id": s["c15"], "round": "R1",
                    "slots": [{"player_id": s["guest"], "position_slot": "ST"}]},
              headers={"Authorization": f"Bearer {s['token']}"})
    assert r.status_code == 200, r.get_json()
    assert [x["player_id"] for x in r.get_json()["slots"]] == [s["guest"]]
