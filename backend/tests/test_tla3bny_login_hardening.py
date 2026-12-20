"""Audit (Dec 2026): tla3bny passwords may be 4-digit PINs, so

* failed logins are limited per account, not only per IP;
* changing the password or the login needs the current password, so a stolen
  token alone can't take the account over;
* a super admin inside "login as" may still reset an account's password.
"""

import os
import tempfile

import pytest


@pytest.fixture()
def app():
    os.environ.setdefault("FLASK_ENV", "development")
    from app import create_app
    from app.config import DevelopmentConfig
    from app.extensions import db, limiter

    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    orig = DevelopmentConfig.SQLALCHEMY_DATABASE_URI
    DevelopmentConfig.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp.name}"
    try:
        app = create_app("development")
        with app.app_context():
            db.create_all()
            limiter.reset()
        yield app
        with app.app_context():
            limiter.reset()
            db.session.remove()
            db.engine.dispose()
    finally:
        DevelopmentConfig.SQLALCHEMY_DATABASE_URI = orig
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def _register(c, username, password="1234"):
    r = c.post("/api/tla3bny/auth/register", json={
        "name": f"Academy {username}", "username": username,
        "password": password, "phone": "01000000000"})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["token"]


def _login(c, login, password, ip="10.0.0.1"):
    return c.post("/api/tla3bny/auth/login",
                  json={"login": login, "password": password},
                  environ_base={"REMOTE_ADDR": ip})


def _creds(c, token, body):
    return c.put("/api/tla3bny/auth/credentials", json=body,
                 headers={"Authorization": f"Bearer {token}"})


def test_failed_logins_are_limited_per_account_across_ips(app):
    c = app.test_client()
    _register(c, "target", "4821")
    # Each guess from a new address: the per-IP limit never trips.
    for i in range(10):
        assert _login(c, "target", f"{i:04d}", ip=f"10.1.0.{i}").status_code == 401
    # The account is now throttled, even for the right PIN from a fresh address.
    assert _login(c, "target", "4821", ip="10.2.0.1").status_code == 429
    # Other accounts are untouched.
    _register(c, "other", "5555")
    assert _login(c, "other", "5555", ip="10.2.0.2").status_code == 200


def test_successful_logins_do_not_count(app):
    c = app.test_client()
    _register(c, "owner", "1234")
    for i in range(12):
        assert _login(c, "owner", "1234", ip=f"10.3.0.{i}").status_code == 200


def test_unknown_login_is_refused_like_a_wrong_password(app):
    c = app.test_client()
    r = _login(c, "nobody", "1234")
    assert r.status_code == 401
    assert r.get_json()["error"] == "Invalid username or password"


def test_password_change_needs_the_current_password(app):
    c = app.test_client()
    token = _register(c, "acad", "1234")
    assert _creds(c, token, {"password": "9999"}).status_code == 403
    assert _creds(c, token, {"password": "9999", "current_password": "0000"}).status_code == 403
    r = _creds(c, token, {"password": "9999", "current_password": "1234"})
    assert r.status_code == 200 and r.get_json()["token"]
    assert _login(c, "acad", "9999").status_code == 200


def test_login_change_needs_the_current_password(app):
    c = app.test_client()
    token = _register(c, "acad2", "1234")
    assert _creds(c, token, {"username": "thief"}).status_code == 403
    assert _creds(c, token, {"email": "thief@example.com"}).status_code == 403
    assert _creds(c, token, {"username": "acad2b", "current_password": "1234"}).status_code == 200
    # Re-sending the unchanged username (the web form always does) needs nothing.
    assert _creds(c, token, {"username": "acad2b"}).status_code == 200


def test_super_admin_login_as_can_reset_without_the_old_password(app):
    from app.extensions import db
    from app.models import Tla3bnyUser

    c = app.test_client()
    _register(c, "forgetful", "1234")
    with app.app_context():
        sa = Tla3bnyUser(username="boss", role="super_admin", status="active")
        sa.set_password("bosspass")
        db.session.add(sa)
        db.session.commit()
        academy_id = Tla3bnyUser.by_login("forgetful").academy_id
    sa_token = _login(c, "boss", "bosspass").get_json()["token"]
    r = c.post(f"/api/tla3bny/auth/impersonate/academy/{academy_id}",
               headers={"Authorization": f"Bearer {sa_token}"})
    assert r.status_code == 200
    imp_token = r.get_json()["token"]
    assert _creds(c, imp_token, {"password": "7777"}).status_code == 200
    assert _login(c, "forgetful", "7777").status_code == 200
