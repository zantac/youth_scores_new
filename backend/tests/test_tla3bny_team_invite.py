"""An organizer adding a team is an invitation the academy must accept.

Before this, any organizer could add any academy's team to their own competition
and at once read every player's national ID and ID papers. Now the entry starts
"invited", grants no access to papers, and only the team's academy can accept
(the squad is queued then) or decline it. The site super admin still adds directly.
"""

import os
import tempfile
from datetime import date

import pytest


@pytest.fixture()
def app():
    os.environ.setdefault("FLASK_ENV", "development")
    from app import create_app
    from app.config import DevelopmentConfig
    from app.extensions import db

    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    orig = DevelopmentConfig.SQLALCHEMY_DATABASE_URI
    DevelopmentConfig.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp.name}"
    try:
        a = create_app("development")
        a.config["RATELIMIT_ENABLED"] = False
        with a.app_context():
            db.create_all()
        yield a
        with a.app_context():
            db.session.remove()
            db.engine.dispose()
    finally:
        DevelopmentConfig.SQLALCHEMY_DATABASE_URI = orig
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def _seed(app):
    from app.extensions import db
    from app.models import (
        Tla3bnyAcademy, Tla3bnyAgeCategory, Tla3bnyCompetition, Tla3bnyCompetitionAdmin,
        Tla3bnyCompetitionAge, Tla3bnyPlayer, Tla3bnyPlayerFile, Tla3bnyPlayerTeam,
        Tla3bnySeason, Tla3bnyTeam, Tla3bnyUser,
    )
    from app.services import tla3bny_auth as auth

    with app.app_context():
        age = Tla3bnyAgeCategory(label="2012", sort_order=0)
        season = Tla3bnySeason(name="2026-2027")
        db.session.add_all([age, season])
        db.session.flush()
        ac = Tla3bnyAcademy(name="Ac", status="approved")
        other = Tla3bnyAcademy(name="Other", status="approved")
        db.session.add_all([ac, other])
        db.session.flush()
        team = Tla3bnyTeam(academy_id=ac.id, age_category_id=age.id, name="T")
        db.session.add(team)
        db.session.flush()
        p = Tla3bnyPlayer(name="Kid", dob=date(2012, 1, 1), national_id="31201010101010")
        db.session.add(p)
        db.session.flush()
        db.session.add(Tla3bnyPlayerTeam(player_id=p.id, team_id=team.id, status="active"))
        db.session.add(Tla3bnyPlayerFile(
            player_id=p.id, file_path="uploads/private/" + "a" * 32 + ".jpg", label="birth"))
        comp = Tla3bnyCompetition(
            name="Cup", season_id=season.id, status="active", registration_open=True)
        db.session.add(comp)
        db.session.flush()
        db.session.add(Tla3bnyCompetitionAge(competition_id=comp.id, age_category_id=age.id))
        org = Tla3bnyUser(username="org", role="competition_admin", status="active",
                          password_hash="x")
        acad = Tla3bnyUser(username="acad", role="academy", status="active",
                           password_hash="x", academy_id=ac.id)
        rival = Tla3bnyUser(username="rival", role="academy", status="active",
                            password_hash="x", academy_id=other.id)
        coach = Tla3bnyUser(username="coach", role="team", status="active",
                            password_hash="x", academy_id=ac.id, team_id=team.id)
        sup = Tla3bnyUser(username="sup", role="super_admin", status="active",
                          password_hash="x")
        db.session.add_all([org, acad, rival, coach, sup])
        db.session.flush()
        db.session.add(Tla3bnyCompetitionAdmin(
            competition_id=comp.id, user_id=org.id, is_owner=True))
        db.session.commit()
        tok = {u.username: auth.generate_token(u) for u in (org, acad, rival, coach, sup)}
        return {"comp": comp.id, "team": team.id, "player": p.id, "tok": tok}


def _h(s, who):
    return {"Authorization": f"Bearer {s['tok'][who]}"}


def _add(c, s, who="org"):
    return c.post(f"/api/tla3bny/competitions/{s['comp']}/teams",
                  json={"team_id": s["team"]}, headers=_h(s, who))


def _roster_size(app, entry_id):
    from app.models import Tla3bnyCompetitionPlayer
    with app.app_context():
        return Tla3bnyCompetitionPlayer.query.filter_by(competition_team_id=entry_id).count()


def test_organizer_add_is_an_invitation_without_access_to_papers(app):
    s = _seed(app)
    c = app.test_client()
    r = _add(c, s)
    assert r.status_code == 201
    entry = r.get_json()
    assert entry["status"] == "invited"
    assert _roster_size(app, entry["id"]) == 0  # squad not queued before consent

    prof = c.get(f"/api/tla3bny/players/{s['player']}", headers=_h(s, "org")).get_json()
    assert "national_id" not in prof and "files" not in prof

    # Not shown as a team of the competition, publicly or in the table.
    pub = c.get(f"/api/tla3bny/competitions/{s['comp']}/teams").get_json()
    assert pub == []


def test_academy_accepts_then_organizer_sees_papers(app):
    s = _seed(app)
    c = app.test_client()
    eid = _add(c, s).get_json()["id"]

    # The academy sees the invitation in its team's competitions.
    entries = c.get(f"/api/tla3bny/teams/{s['team']}/competition-entries",
                    headers=_h(s, "acad")).get_json()
    assert [e["status"] for e in entries] == ["invited"]

    r = c.post(f"/api/tla3bny/competition-teams/{eid}/accept", headers=_h(s, "acad"))
    assert r.status_code == 200
    assert r.get_json()["status"] == "active"
    assert _roster_size(app, eid) == 1  # squad queued for approval now

    prof = c.get(f"/api/tla3bny/players/{s['player']}", headers=_h(s, "org")).get_json()
    assert prof["national_id"] == "31201010101010"
    assert prof["files"]

    # Answering twice is refused.
    again = c.post(f"/api/tla3bny/competition-teams/{eid}/accept", headers=_h(s, "acad"))
    assert again.status_code == 409


def test_academy_declines_and_the_entry_is_gone(app):
    from app.models import Tla3bnyCompetitionTeam
    s = _seed(app)
    c = app.test_client()
    eid = _add(c, s).get_json()["id"]
    r = c.post(f"/api/tla3bny/competition-teams/{eid}/decline", headers=_h(s, "acad"))
    assert r.status_code == 200
    with app.app_context():
        assert Tla3bnyCompetitionTeam.query.get(eid) is None


@pytest.mark.parametrize("who", ["org", "rival", "coach"])
def test_only_the_teams_academy_can_answer(app, who):
    s = _seed(app)
    c = app.test_client()
    eid = _add(c, s).get_json()["id"]
    for action in ("accept", "decline"):
        r = c.post(f"/api/tla3bny/competition-teams/{eid}/{action}", headers=_h(s, who))
        assert r.status_code == 403


def test_super_admin_still_adds_directly(app):
    s = _seed(app)
    c = app.test_client()
    r = _add(c, s, "sup")
    assert r.status_code == 201
    assert r.get_json()["status"] == "active"
    assert _roster_size(app, r.get_json()["id"]) == 1
