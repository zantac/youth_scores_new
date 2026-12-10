"""A data-entry account that is deleted or disabled loses access at once, and its
old token never comes back to life on a new account that is given the same id."""

import os
import tempfile

os.environ.setdefault("FLASK_ENV", "development")

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models import AdminUser
from app.services import auth


@pytest.fixture
def app():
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
    return app


def _account(app, username, role="clerk"):
    with app.app_context():
        user = AdminUser(username=username, role=role)
        user.set_password("password123")
        db.session.add(user)
        db.session.commit()
        return user.id, auth.generate_token(user)


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_deleted_clerk_is_locked_out(app):
    client = app.test_client()
    _, boss = _account(app, "boss", "superadmin")
    clerk_id, clerk = _account(app, "clerk")
    assert client.get("/api/auth/me", headers=_bearer(clerk)).status_code == 200

    assert client.delete(f"/api/admin/users/{clerk_id}", headers=_bearer(boss)).status_code == 200

    assert client.get("/api/auth/me", headers=_bearer(clerk)).status_code == 401
    login = client.post("/api/auth/login", json={"username": "clerk", "password": "password123"})
    assert login.status_code == 401


def test_disabled_clerk_is_locked_out(app):
    client = app.test_client()
    _, boss = _account(app, "boss", "superadmin")
    clerk_id, clerk = _account(app, "clerk")

    r = client.patch(f"/api/admin/users/{clerk_id}", json={"is_active": False}, headers=_bearer(boss))
    assert r.status_code == 200

    assert client.get("/api/auth/me", headers=_bearer(clerk)).status_code == 401


def test_deleted_clerks_token_does_not_work_on_a_reused_id(app):
    client = app.test_client()
    _, boss = _account(app, "boss", "superadmin")
    old_id, old_token = _account(app, "gone")
    client.delete(f"/api/admin/users/{old_id}", headers=_bearer(boss))

    # SQLite hands the freed highest id to the next account.
    new_id, new_token = _account(app, "someone_else", "superadmin")
    assert new_id == old_id

    assert client.get("/api/auth/me", headers=_bearer(old_token)).status_code == 401
    assert client.get("/api/auth/me", headers=_bearer(new_token)).status_code == 200
