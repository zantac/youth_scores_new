"""Audit T-1 (rest): an organizer sees a player's papers only for their own
competition. The player's global identity papers (not tied to a competition)
stay visible, since the organizer needs them to check the player. Papers the
academy uploaded for *another* organizer's competition do not show. The
academy and the super admin still see everything."""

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
    """One player on one team, entered in two competitions run by different
    organizers, with a global paper and one paper per competition."""
    from app.extensions import db
    from app.models import (
        Tla3bnyAcademy, Tla3bnyAgeCategory, Tla3bnyCompetition, Tla3bnyCompetitionAdmin,
        Tla3bnyCompetitionAge, Tla3bnyCompetitionPlayer, Tla3bnyCompetitionTeam,
        Tla3bnyPlayer, Tla3bnyPlayerFile, Tla3bnyPlayerTeam, Tla3bnySeason, Tla3bnyTeam,
        Tla3bnyUser,
    )
    from app.services import tla3bny_auth as auth

    with app.app_context():
        age = Tla3bnyAgeCategory(label="2012", sort_order=0)
        season = Tla3bnySeason(name="2026-2027")
        db.session.add_all([age, season])
        db.session.flush()
        ac = Tla3bnyAcademy(name="Ac", status="approved")
        db.session.add(ac)
        db.session.flush()
        team = Tla3bnyTeam(academy_id=ac.id, age_category_id=age.id, name="T")
        p = Tla3bnyPlayer(name="Kid", dob=date(2012, 1, 1), national_id="31201010101010")
        db.session.add_all([team, p])
        db.session.flush()
        db.session.add(Tla3bnyPlayerTeam(player_id=p.id, team_id=team.id, status="active"))

        users, labels = {}, {}
        for name in ("a", "b"):
            comp = Tla3bnyCompetition(name=f"Cup {name}", season_id=season.id, status="active")
            db.session.add(comp)
            db.session.flush()
            cage = Tla3bnyCompetitionAge(competition_id=comp.id, age_category_id=age.id)
            db.session.add(cage)
            db.session.flush()
            entry = Tla3bnyCompetitionTeam(
                competition_id=comp.id, team_id=team.id, age_category_id=age.id,
                competition_age_id=cage.id, status="active")
            db.session.add(entry)
            db.session.flush()
            reg = Tla3bnyCompetitionPlayer(
                competition_team_id=entry.id, player_id=p.id, status="pending")
            db.session.add(reg)
            db.session.flush()
            db.session.add(Tla3bnyPlayerFile(
                player_id=p.id, competition_player_id=reg.id, label=f"paper-{name}",
                file_path="uploads/private/" + name * 32 + ".jpg"))
            org = Tla3bnyUser(username=f"org{name}", role="competition_admin",
                              status="active", password_hash="x")
            db.session.add(org)
            db.session.flush()
            db.session.add(Tla3bnyCompetitionAdmin(
                competition_id=comp.id, user_id=org.id, is_owner=True))
            users[f"org{name}"] = org
        db.session.add(Tla3bnyPlayerFile(
            player_id=p.id, label="birth", file_path="uploads/private/" + "g" * 32 + ".jpg"))
        acad = Tla3bnyUser(username="acad", role="academy", status="active",
                           password_hash="x", academy_id=ac.id)
        sup = Tla3bnyUser(username="sup", role="super_admin", status="active",
                          password_hash="x")
        stranger = Tla3bnyUser(username="x", role="competition_admin", status="active",
                               password_hash="x")
        db.session.add_all([acad, sup, stranger])
        db.session.commit()
        users.update(acad=acad, sup=sup, stranger=stranger)
        return p.id, {k: auth.generate_token(u) for k, u in users.items()}


def _labels(app, pid, token):
    r = app.test_client().get(f"/api/tla3bny/players/{pid}",
                              headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    body = r.get_json()
    if "files" not in body:
        return None
    assert body["file_count"] == len(body["files"])
    return sorted(f["label"] for f in body["files"])


def test_an_organizer_sees_only_their_own_competitions_papers(app):
    pid, tok = _seed(app)
    assert _labels(app, pid, tok["orga"]) == ["birth", "paper-a"]
    assert _labels(app, pid, tok["orgb"]) == ["birth", "paper-b"]


def test_the_academy_and_super_admin_still_see_every_paper(app):
    pid, tok = _seed(app)
    everything = ["birth", "paper-a", "paper-b"]
    assert _labels(app, pid, tok["acad"]) == everything
    assert _labels(app, pid, tok["sup"]) == everything


def test_an_unrelated_organizer_sees_no_papers(app):
    pid, tok = _seed(app)
    assert _labels(app, pid, tok["stranger"]) is None
