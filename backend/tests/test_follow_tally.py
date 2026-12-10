"""The public follower tally counts real follows only: a well-formed device id,
a competition or team that exists, and a bounded number of rows per device."""

import os
import tempfile
from datetime import date

os.environ.setdefault("FLASK_ENV", "development")

import pytest

from app import create_app
from app.api import admin as admin_api
from app.config import DevelopmentConfig
from app.extensions import db
from app.models import AgeGroup, Club, Competition, DeviceFollow, Season, Team


@pytest.fixture
def setup():
    tmpdb = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmpdb.close()
    orig = DevelopmentConfig.SQLALCHEMY_DATABASE_URI
    DevelopmentConfig.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmpdb.name}"
    try:
        app = create_app("development")
    finally:
        DevelopmentConfig.SQLALCHEMY_DATABASE_URI = orig
    app.config["RATELIMIT_ENABLED"] = False
    with app.app_context():
        db.create_all()
        ag = AgeGroup(name_ar="تحت 15", name_en="U15", oldest_birth_year=2011)
        club = Club(name_ar="نادي", name_en="Club")
        season = Season(name_ar="2026", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
        db.session.add_all([ag, club, season])
        db.session.flush()
        team = Team(club_id=club.id, age_group_id=ag.id)
        comp = Competition(season_id=season.id, age_group_id=ag.id, code="c", name_ar="الدوري")
        db.session.add_all([team, comp])
        db.session.commit()
        ids = {"team": team.id, "comp": comp.id}
    return app, ids


def _rows(app):
    with app.app_context():
        return DeviceFollow.query.count()


def _follow(client, device, kind, target, subscribe=True):
    return client.post("/api/follows", json={
        "device_id": device, "kind": kind, "id": target, "subscribe": subscribe})


def test_real_follows_from_both_clients_count_once(setup):
    app, ids = setup
    c = app.test_client()
    web = "3f2b8c1e-4a5d-4e6f-9a7b-1c2d3e4f5a6b"   # crypto.randomUUID()
    android = "a-0123456789abcdef01236a1b2c3d4e5f"  # app_provider._ensureDeviceId
    assert _follow(c, web, "comp", ids["comp"]).get_json() == {"ok": True}
    assert _follow(c, web, "comp", ids["comp"]).get_json() == {"ok": True}  # startup re-assert
    assert _follow(c, android, "team", ids["team"]).get_json() == {"ok": True}
    assert _rows(app) == 2

    assert _follow(c, web, "comp", ids["comp"], subscribe=False).get_json() == {"ok": True}
    assert _rows(app) == 1


def test_made_up_targets_and_ids_are_refused(setup):
    app, ids = setup
    c = app.test_client()
    assert _follow(c, "device-1234", "comp", 99999).status_code == 404
    assert _follow(c, "device-1234", "team", 99999).status_code == 404
    for bad in ("", "short", "x" * 65, "has spaces in it", "<script>alert(1)</script>"):
        assert _follow(c, bad, "comp", ids["comp"]).status_code == 400, bad
    assert _rows(app) == 0


def test_one_device_cannot_add_endless_rows(setup, monkeypatch):
    app, ids = setup
    monkeypatch.setattr(admin_api, "MAX_FOLLOWS_PER_DEVICE", 1)
    c = app.test_client()
    assert _follow(c, "device-1234", "comp", ids["comp"]).status_code == 200
    assert _follow(c, "device-1234", "team", ids["team"]).status_code == 429
    # Re-asserting an existing follow at the cap is still fine.
    assert _follow(c, "device-1234", "comp", ids["comp"]).status_code == 200
    assert _rows(app) == 1
