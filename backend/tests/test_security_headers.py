"""Every response carries the browser hardening headers; HSTS only over https."""

import os
import tempfile

os.environ.setdefault("FLASK_ENV", "development")

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db


def _app():
    tmpdb = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmpdb.close()
    orig = DevelopmentConfig.SQLALCHEMY_DATABASE_URI
    DevelopmentConfig.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmpdb.name}"
    try:
        app = create_app("development")
    finally:
        DevelopmentConfig.SQLALCHEMY_DATABASE_URI = orig
    with app.app_context():
        db.create_all()
    return app


def test_hardening_headers_on_api_and_errors():
    client = _app().test_client()
    for path in ("/health", "/api/auth/me", "/uploads/nope.png"):
        h = client.get(path).headers
        assert h["X-Content-Type-Options"] == "nosniff", path
        assert h["X-Frame-Options"] == "SAMEORIGIN", path
        assert h["Content-Security-Policy"] == "frame-ancestors 'self'", path
        assert h["Referrer-Policy"] == "strict-origin-when-cross-origin", path


def test_hsts_only_over_https():
    client = _app().test_client()
    assert "Strict-Transport-Security" not in client.get("/health").headers
    # Railway's proxy says the original request was https.
    r = client.get("/health", headers={"X-Forwarded-Proto": "https"})
    assert r.headers["Strict-Transport-Security"] == "max-age=31536000"
