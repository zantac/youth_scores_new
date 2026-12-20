"""Audit T-2: only an organizer or the super admin may skip the tla3bny server
cache with Cache-Control: no-store. A visitor (or a self-registered academy)
sending the header gets the cache, so it can't be used to load the server."""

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


def _tokens(app):
    from app.extensions import db
    from app.models import Tla3bnyUser
    from app.services import tla3bny_auth

    out = {}
    with app.app_context():
        for role in ("super_admin", "competition_admin", "academy", "team"):
            u = Tla3bnyUser(username=role, role=role, status="active")
            u.set_password("1234")
            db.session.add(u)
            db.session.flush()
            out[role] = tla3bny_auth.generate_token(u)
        db.session.commit()
    return out


def _fresh(app, headers):
    from app.api.tla3bny._helpers import _fresh_requested

    with app.test_request_context("/api/tla3bny/home", headers=headers):
        return _fresh_requested()


@pytest.mark.parametrize("role,expected", [
    ("super_admin", True),
    ("competition_admin", True),
    ("academy", False),
    ("team", False),
])
def test_only_staff_tokens_skip_the_cache(app, role, expected):
    token = _tokens(app)[role]
    headers = {"Cache-Control": "no-store", "Authorization": f"Bearer {token}"}
    assert _fresh(app, headers) is expected


def test_a_visitors_no_store_is_served_from_cache(app):
    assert _fresh(app, {"Cache-Control": "no-store"}) is False
    assert _fresh(app, {"Cache-Control": "no-cache"}) is False
    assert _fresh(app, {"Cache-Control": "no-store", "Authorization": "Bearer junk"}) is False


def test_staff_without_the_header_still_get_the_cache(app):
    token = _tokens(app)["super_admin"]
    assert _fresh(app, {"Authorization": f"Bearer {token}"}) is False


def test_the_competition_feed_is_cached_for_a_visitor(app, monkeypatch):
    # End to end: a visitor's no-store hits the cache, not the builder.
    from app.services import cache

    calls = {"n": 0}
    real = cache.get_or_compute

    def spy(key, ttl, build):
        calls["n"] += 1
        return real(key, ttl, build)

    monkeypatch.setattr(cache, "get_or_compute", spy)
    c = app.test_client()
    c.get("/api/tla3bny/home", headers={"Cache-Control": "no-store"})
    assert calls["n"] >= 1
