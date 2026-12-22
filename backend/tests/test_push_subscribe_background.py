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


def test_watchdog_clears_finished_requests(app):
    from app import watchdog

    assert app.test_client().get("/health").status_code == 200
    assert watchdog.stuck_requests(time.monotonic() + 10_000, 0) == []


def test_watchdog_tracks_at_the_outermost_wsgi_layer(app):
    from app import watchdog

    assert isinstance(app.wsgi_app, watchdog._RequestTracker)


def test_bad_token_is_rejected_without_leaking_a_pending_slot(app, monkeypatch):
    from app.services import notifications as n

    monkeypatch.setattr(n, "is_configured", lambda: True)
    before = n.sub_jobs_pending()
    for bad in ("\ud800" * 120, "tok en", "tok/../x"):
        assert n.subscribe_token_to_topic(bad, "news") == {
            "status": "error", "error": "invalid token"}
    assert n.sub_jobs_pending() == before


def test_reading_the_request_body_counts_as_progress():
    import io

    from app import watchdog

    key = -777
    with watchdog._lock:
        watchdog._inflight[key] = (time.monotonic() - 500, "POST /upload")
    try:
        body = watchdog._ProgressInput(io.BytesIO(b"chunk"), key)
        assert body.read(2) == b"ch"
        assert watchdog.stuck_requests(time.monotonic(), 120) == []
    finally:
        with watchdog._lock:
            watchdog._inflight.pop(key, None)


def test_trickled_body_past_the_deadline_fails_only_that_request(monkeypatch):
    import io

    from werkzeug.exceptions import RequestTimeout

    from app import watchdog

    monkeypatch.setenv("REQUEST_BODY_DEADLINE_SECONDS", "300")
    body = watchdog._ProgressInput(io.BytesIO(b"x" * 10), key=-778)
    assert body.read(1) == b"x"
    body._started -= 301  # the client has been trickling for over 5 minutes
    with pytest.raises(RequestTimeout):
        body.read(1)


def test_slow_upload_over_http_gets_408(app, monkeypatch):
    from app import watchdog

    monkeypatch.setenv("REQUEST_BODY_DEADLINE_SECONDS", "300")
    real_init = watchdog._ProgressInput.__init__

    def aged_init(self, stream, key):
        real_init(self, stream, key)
        self._started -= 301

    monkeypatch.setattr(watchdog._ProgressInput, "__init__", aged_init)
    r = app.test_client().post("/api/push/subscribe", json={"token": "t" * 150})
    assert r.status_code == 408


def test_logged_path_cannot_forge_log_lines():
    from app import watchdog

    safe = watchdog._safe("/x\n[watchdog] CRITICAL fake\r" + "a" * 500, 200)
    assert "\n" not in safe and "\r" not in safe
    assert len(safe) <= 200 * 4


def test_watchdog_restarts_only_when_every_thread_is_stuck():
    from app import watchdog

    assert not watchdog.should_restart(stuck_count=1, threads=4)  # one slow upload
    assert not watchdog.should_restart(stuck_count=3, threads=4)
    assert watchdog.should_restart(stuck_count=4, threads=4)


def test_watchdog_reports_requests_past_the_limit():
    from app import watchdog

    key = -12345  # not a real thread id
    with watchdog._lock:
        watchdog._inflight[key] = (time.monotonic() - 200, "GET /api/matches")
    try:
        stuck = watchdog.stuck_requests(time.monotonic(), 120)
        assert [label for _, label in stuck] == ["GET /api/matches"]
        assert watchdog.stuck_requests(time.monotonic(), 300) == []
    finally:
        with watchdog._lock:
            watchdog._inflight.pop(key, None)
