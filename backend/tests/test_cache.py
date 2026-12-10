"""The in-process feed cache: memoises within the TTL, bypassed on a no-store
refresh from a signed-in admin so their edit still appears immediately. Anyone
else's no-store (every browser's live poll sends one) is served from cache."""

import os
import tempfile

os.environ.setdefault("FLASK_ENV", "development")

from app import create_app
from app.extensions import db
from app.services import cache


def test_get_or_compute_memoises_then_recomputes():
    cache.clear()
    calls = {"n": 0}

    def build():
        calls["n"] += 1
        return calls["n"]

    # ttl far in the future -> second call is a hit.
    assert cache.get_or_compute("k", 100, build) == 1
    assert cache.get_or_compute("k", 100, build) == 1
    assert calls["n"] == 1
    # ttl 0 -> always stale -> recompute.
    assert cache.get_or_compute("k2", 0, build) == 2
    assert cache.get_or_compute("k2", 0, build) == 3


def _app():
    tmpdb = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmpdb.close()
    app = create_app("development")
    app.config.update(SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmpdb.name}")
    with app.app_context():
        db.create_all()
    return app


def test_data_endpoint_caches_then_bypasses_on_no_store(monkeypatch):
    cache.clear()
    from app.api import serializers

    calls = {"n": 0}
    monkeypatch.setattr(
        serializers, "config_blob", lambda base: calls.__setitem__("n", calls["n"] + 1) or {"v": calls["n"]}
    )
    c = _app().test_client()

    # Two normal hits -> computed once (second served from cache).
    c.get("/api/data")
    c.get("/api/data")
    assert calls["n"] == 1

    # A visitor's no-store refresh is still served from cache.
    c.get("/api/data", headers={"Cache-Control": "no-store"})
    c.get("/api/data", headers={"Cache-Control": "no-cache"})
    assert calls["n"] == 1

    # A bogus token doesn't count as an admin either.
    c.get("/api/data", headers={"Cache-Control": "no-store", "Authorization": "Bearer junk"})
    assert calls["n"] == 1

    # An admin's no-store refresh bypasses the cache -> recomputes.
    c.get("/api/data", headers={"Cache-Control": "no-store", "X-Admin-Key": "dev-admin-key"})
    assert calls["n"] == 2


def test_signed_in_admin_token_bypasses_cache(monkeypatch):
    cache.clear()
    from app.api import serializers
    from app.models import AdminUser
    from app.services import auth

    calls = {"n": 0}
    monkeypatch.setattr(
        serializers, "config_blob", lambda base: calls.__setitem__("n", calls["n"] + 1) or {"v": calls["n"]}
    )
    tmpdb = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmpdb.close()
    from app.config import DevelopmentConfig
    orig = DevelopmentConfig.SQLALCHEMY_DATABASE_URI
    DevelopmentConfig.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmpdb.name}"
    try:
        app = create_app("development")
    finally:
        DevelopmentConfig.SQLALCHEMY_DATABASE_URI = orig
    with app.app_context():
        db.create_all()
        u = AdminUser(username="clerk", role="clerk")
        u.set_password("password123")
        db.session.add(u)
        db.session.commit()
        token = auth.generate_token(u)
    c = app.test_client()

    c.get("/api/data")
    assert calls["n"] == 1
    # Without no-store the token changes nothing: the cache serves it.
    c.get("/api/data", headers={"Authorization": f"Bearer {token}"})
    assert calls["n"] == 1
    c.get("/api/data", headers={"Cache-Control": "no-store", "Authorization": f"Bearer {token}"})
    assert calls["n"] == 2
