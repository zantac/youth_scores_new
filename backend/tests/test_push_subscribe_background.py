"""Web topic (un)subscribes run off the request thread, and the hung-worker
watchdog tracks in-flight requests.

Regression for the Dec 2026 outage: inline calls to a slow iid.googleapis.com
tied up every gunicorn thread and the whole site returned 502."""

import os
import tempfile
import threading
import time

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
            db.session.remove()
            db.engine.dispose()
    finally:
        DevelopmentConfig.SQLALCHEMY_DATABASE_URI = orig
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def test_subscribe_returns_before_the_google_call_finishes(app, monkeypatch):
    from app.services import notifications as n

    release = threading.Event()
    done = threading.Event()
    seen = {}

    def slow_subscribe(token, topic):
        release.wait(5)
        from flask import current_app
        seen["app"] = current_app.name  # ran inside an app context
        seen["topic"] = topic
        done.set()

    monkeypatch.setattr(n, "is_configured", lambda: True)
    monkeypatch.setattr(n, "_subscribe_now", slow_subscribe)

    t0 = time.monotonic()
    result = n.subscribe_token_to_topic("tok", "news")
    assert time.monotonic() - t0 < 1
    assert result == {"status": "queued", "topic": "news"}

    release.set()
    assert done.wait(5)
    assert seen == {"app": app.name, "topic": "news"}


def test_unsubscribe_is_queued_too(app, monkeypatch):
    from app.services import notifications as n

    done = threading.Event()
    monkeypatch.setattr(n, "is_configured", lambda: True)
    monkeypatch.setattr(n, "_unsubscribe_now", lambda token, topic: done.set())

    assert n.unsubscribe_token_from_topic("tok", "news")["status"] == "queued"
    assert done.wait(5)


def test_backlog_is_capped(app, monkeypatch):
    from app.services import notifications as n

    monkeypatch.setattr(n, "is_configured", lambda: True)
    monkeypatch.setattr(n, "_SUB_PENDING_MAX", 0)
    assert n.subscribe_token_to_topic("tok", "news") == {"status": "error", "error": "busy"}


def test_invalid_topic_and_dry_run_answer_synchronously(app):
    from app.services import notifications as n

    assert n.subscribe_token_to_topic("tok", "bad topic!")["status"] == "error"
    # No credentials in tests -> dry run, no network, no queue.
    assert n.subscribe_token_to_topic("tok", "news")["status"] == "dry_run"


def test_same_device_jobs_run_in_order(app, monkeypatch):
    """A follow then unfollow must reach Google in that order, or the device ends
    up subscribed after unfollowing."""
    from app.services import notifications as n

    release = threading.Event()
    order = []
    done = threading.Event()

    def slow_sub(token, topic):
        release.wait(5)  # the subscribe is slow...
        order.append("sub")

    def fast_unsub(token, topic):  # ...the unsubscribe is instant
        order.append("unsub")
        done.set()

    monkeypatch.setattr(n, "is_configured", lambda: True)
    monkeypatch.setattr(n, "_subscribe_now", slow_sub)
    monkeypatch.setattr(n, "_unsubscribe_now", fast_unsub)

    n.subscribe_token_to_topic("device-a", "results")
    n.unsubscribe_token_from_topic("device-a", "results")
    release.set()
    assert done.wait(5)
    assert order == ["sub", "unsub"]


def test_repeat_of_pending_action_is_dropped_but_a_flip_is_not(app, monkeypatch):
    from app.services import notifications as n

    release = threading.Event()
    calls = []
    finished = threading.Semaphore(0)

    def record(action):
        def _job(token, topic):
            release.wait(5)
            calls.append(action)
            finished.release()
        return _job

    monkeypatch.setattr(n, "is_configured", lambda: True)
    monkeypatch.setattr(n, "_subscribe_now", record("sub"))
    monkeypatch.setattr(n, "_unsubscribe_now", record("unsub"))

    n.subscribe_token_to_topic("device-b", "news")
    n.subscribe_token_to_topic("device-b", "news")    # repeat -> dropped
    n.unsubscribe_token_from_topic("device-b", "news")
    n.subscribe_token_to_topic("device-b", "news")    # flips back -> kept
    release.set()
    for _ in range(3):
        assert finished.acquire(timeout=5)
    time.sleep(0.1)
    assert calls == ["sub", "unsub", "sub"]
    assert n.sub_jobs_pending() == 0


def test_bad_token_is_rejected_without_leaking_a_pending_slot(app, monkeypatch):
    from app.services import notifications as n

    monkeypatch.setattr(n, "is_configured", lambda: True)
    before = n.sub_jobs_pending()
    for bad in ("\ud800" * 120, "tok en", "tok/../x"):
        assert n.subscribe_token_to_topic(bad, "news") == {
            "status": "error", "error": "invalid token"}
    assert n.sub_jobs_pending() == before



# ── watchdog ────────────────────────────────────────────────────────────────

class _ReadOnlyBody:
    """Like gunicorn's request Body: read/readline/readlines/iter, no readinto."""

    def __init__(self, data: bytes):
        import io
        self._buf = io.BytesIO(data)

    def read(self, size=None):
        return self._buf.read() if size is None else self._buf.read(size)

    def readline(self, size=None):
        return self._buf.readline() if size is None else self._buf.readline(size)

    def readlines(self, size=None):
        return self._buf.readlines()

    def __iter__(self):
        return iter(self._buf)


class _FakeSock:
    def __init__(self):
        self.shut = []

    def shutdown(self, how):
        self.shut.append(how)


@pytest.fixture()
def inflight():
    """Register fake in-flight requests; removes them afterwards."""
    from app import watchdog

    keys = []

    def add(label, age, reading=False, body_age=None, sock=None):
        now = time.monotonic()
        req = watchdog._Req(label, now - age, sock)
        req.reading = reading
        if body_age is not None:
            req.body_started = now - body_age
        key = -100000 - len(keys)
        with watchdog._lock:
            watchdog._inflight[key] = req
        keys.append(key)
        return req

    yield add
    with watchdog._lock:
        for k in keys:
            watchdog._inflight.pop(k, None)


def test_watchdog_tracks_at_the_outermost_wsgi_layer(app):
    from app import watchdog

    assert isinstance(app.wsgi_app, watchdog._RequestTracker)


def test_finished_requests_are_forgotten(app):
    from app import watchdog

    assert app.test_client().get("/health").status_code == 200
    _, stuck = watchdog.check(time.monotonic() + 10_000, 1, 1)
    assert stuck == []


def test_post_body_works_through_a_stream_without_readinto(app):
    """gunicorn's Body has no readinto; wrapping must not make Werkzeug call one
    (that broke every POST body in an earlier version of this change)."""
    from app import watchdog

    body = watchdog._ProgressInput(_ReadOnlyBody(b'{"a": 1}\nline2\n'), watchdog._Req("x", 0))
    assert not hasattr(body._stream, "readinto")
    buf = bytearray(4)
    assert body.readinto(buf) == 4 and bytes(buf) == b'{"a"'
    assert body.readline() == b": 1}\n"
    assert list(body) == [b"line2\n"]

    # End to end: a JSON POST through a read-only stream, as under gunicorn.
    import io
    raw = b'{"token": "' + b"t" * 150 + b'"}'
    environ_overrides = {"wsgi.input": _ReadOnlyBody(raw)}
    r = app.test_client().post(
        "/api/push/subscribe",
        data=io.BytesIO(raw),
        content_type="application/json",
        environ_overrides=environ_overrides,
    )
    assert r.status_code == 200
    assert r.get_json()["subscribed"]["news"]["status"] == "dry_run"


def test_a_stuck_handler_counts(inflight):
    from app import watchdog

    inflight("GET /api/matches", age=200)
    _, stuck = watchdog.check(time.monotonic(), 120, 300)
    assert [label for _, label in stuck] == ["GET /api/matches"]
    _, stuck = watchdog.check(time.monotonic(), 300, 300)
    assert stuck == []


def test_a_slow_body_is_cut_and_never_counts_toward_a_restart(inflight):
    from app import watchdog

    quiet = _FakeSock()
    trickler = _FakeSock()
    fine = _FakeSock()
    # Client gone quiet for 200s mid-body.
    inflight("POST /upload", age=200, reading=True, body_age=200, sock=quiet)
    # Client sending a byte now and then (recent progress), but 400s in total.
    inflight("POST /upload", age=1, reading=True, body_age=400, sock=trickler)
    # A normal upload in progress.
    inflight("POST /upload", age=1, reading=True, body_age=20, sock=fine)

    to_cut, stuck = watchdog.check(time.monotonic(), 120, 300)
    assert stuck == []
    assert set(map(id, to_cut)) == {id(quiet), id(trickler)}
    for s in to_cut:
        watchdog._cut(s)
    assert quiet.shut and trickler.shut and not fine.shut
    # Each socket is cut once only.
    assert watchdog.check(time.monotonic(), 120, 300)[0] == []


def test_a_cut_body_fails_only_that_request():
    from werkzeug.exceptions import RequestTimeout

    from app import watchdog

    req = watchdog._Req("POST /upload", time.monotonic())
    body = watchdog._ProgressInput(_ReadOnlyBody(b"abc"), req)
    assert body.read(1) == b"a"
    req.cut = True  # the watchdog shut the socket's read side
    with pytest.raises(RequestTimeout):
        body.read(1)


def test_restart_only_when_every_thread_is_stuck():
    from app import watchdog

    assert not watchdog.should_restart(stuck_count=1, threads=4)
    assert not watchdog.should_restart(stuck_count=3, threads=4)
    assert watchdog.should_restart(stuck_count=4, threads=4)


def test_logged_path_cannot_forge_log_lines():
    from app import watchdog

    safe = watchdog._safe("/x\n[watchdog] CRITICAL fake\r" + "a" * 500, 200)
    assert "\n" not in safe and "\r" not in safe
    assert len(safe) <= 200 * 4


# ── database timeouts ───────────────────────────────────────────────────────

def _flask_with(uri):
    from flask import Flask
    f = Flask("t")
    f.config["SQLALCHEMY_DATABASE_URI"] = uri
    f.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}
    return f


def test_mysql_gets_connect_read_write_timeouts(monkeypatch):
    from app import _apply_db_timeouts

    for env in ("DB_CONNECT_TIMEOUT", "DB_READ_TIMEOUT", "DB_WRITE_TIMEOUT"):
        monkeypatch.delenv(env, raising=False)
    shared = {"pool_pre_ping": True}
    f = _flask_with("mysql+pymysql://u:p@h/db")
    f.config["SQLALCHEMY_ENGINE_OPTIONS"] = shared
    _apply_db_timeouts(f)
    opts = f.config["SQLALCHEMY_ENGINE_OPTIONS"]
    assert opts["connect_args"] == {
        "connect_timeout": 10, "read_timeout": 60, "write_timeout": 60}
    assert opts["pool_pre_ping"] is True
    assert "connect_args" not in shared  # the Config class's dict is untouched


def test_zero_turns_a_db_timeout_off_for_migrations(monkeypatch):
    from app import _apply_db_timeouts

    monkeypatch.setenv("DB_READ_TIMEOUT", "0")
    monkeypatch.setenv("DB_WRITE_TIMEOUT", "0")
    f = _flask_with("mysql+pymysql://u:p@h/db")
    _apply_db_timeouts(f)
    assert f.config["SQLALCHEMY_ENGINE_OPTIONS"]["connect_args"] == {"connect_timeout": 10}


def test_sqlite_is_left_alone():
    from app import _apply_db_timeouts

    f = _flask_with("sqlite:///x.db")
    _apply_db_timeouts(f)
    assert "connect_args" not in f.config["SQLALCHEMY_ENGINE_OPTIONS"]
