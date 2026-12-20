"""Audit T-3: sign-in looks a login up in the username *and* the email column,
so one account's username must never equal another account's email. Before
the fix, registering username = someone's email made the victim's email login
return the attacker's row (401 for the victim)."""

import os
import tempfile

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
        app = create_app("development")
        with app.app_context():
            db.create_all()
        yield app
        with app.app_context():
            db.session.remove()
            db.engine.dispose()
    finally:
        DevelopmentConfig.SQLALCHEMY_DATABASE_URI = orig
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def _register(c, username, email=None, password="1234"):
    body = {"name": f"Academy {username}", "username": username,
            "password": password, "phone": "01000000000"}
    if email:
        body["email"] = email
    return c.post("/api/tla3bny/auth/register", json=body)


def _login(c, login, password):
    return c.post("/api/tla3bny/auth/login", json={"login": login, "password": password})


def test_a_username_equal_to_another_accounts_email_is_refused(app):
    c = app.test_client()
    assert _register(c, "victim", "victim@example.com", "victim1").status_code == 201
    assert _register(c, "VICTIM@example.com", password="attack1").status_code == 409
    assert _login(c, "victim@example.com", "victim1").status_code == 200


def test_an_email_equal_to_another_accounts_username_is_refused(app):
    c = app.test_client()
    assert _register(c, "victim", password="victim1").status_code == 201
    assert _register(c, "other", "victim", "attack1").status_code == 409


def test_registering_with_an_email_as_username_still_works(app):
    # The single login box may hold an email; it is stored as both columns of
    # the same account, which must not count as a clash with itself.
    c = app.test_client()
    assert _register(c, "owner@example.com", password="owner1").status_code == 201
    assert _login(c, "owner@example.com", "owner1").status_code == 200


def test_old_colliding_rows_resolve_to_the_owner_of_the_matching_column(app):
    from app.extensions import db
    from app.models import Tla3bnyUser

    with app.app_context():
        attacker = Tla3bnyUser(username="victim@example.com", role="academy", status="active")
        attacker.set_password("attack1")
        db.session.add(attacker)
        db.session.flush()
        victim = Tla3bnyUser(username="victim", email="victim@example.com",
                             role="academy", status="active")
        victim.set_password("victim1")
        squatter = Tla3bnyUser(username="sq", email="victim", role="academy", status="active")
        squatter.set_password("sq1234")
        db.session.add_all([victim, squatter])
        db.session.commit()
        victim_id = victim.id

        assert Tla3bnyUser.by_login("victim@example.com").id == victim_id
        assert Tla3bnyUser.by_login("VICTIM").id == victim_id


def test_renaming_your_username_to_another_accounts_email_is_refused(app):
    # The path the audit PoC used: signup copies an emailish username into the
    # email column (so the email check caught it there), but changing the
    # username afterwards only compared usernames.
    c = app.test_client()
    assert _register(c, "victim", "victim@example.com", "victim1").status_code == 201
    assert _register(c, "attacker", password="attack1").status_code == 201
    token = _login(c, "attacker", "attack1").get_json()["token"]
    r = c.put("/api/tla3bny/auth/credentials", json={"username": "victim@example.com", "current_password": "attack1"},
              headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 409
    assert _login(c, "victim@example.com", "victim1").status_code == 200
