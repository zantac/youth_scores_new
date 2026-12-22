"""Hung-worker watchdog: restart a gunicorn worker whose request threads are all stuck.

gunicorn's gthread worker only times out when its *main loop* stalls, so request
threads that block forever (a socket with no timeout, a lock, a dead upstream)
are never killed: once all of them are stuck, the site returns 502 for every
request while Railway still reports the service "Online". That happened in Dec
2026. Railway's healthcheck only runs during a deploy, so it can't catch it.

A WSGI middleware (outermost, so before_request hooks are covered too) records
when each in-flight request started. A daemon thread, started in each worker by
gunicorn's post_fork hook (backend/gunicorn.conf.py), checks them every few
seconds. When EVERY request thread of the worker has been busy on one request
for longer than WATCHDOG_HANG_SECONDS (default 120; 0 disables), the worker can
serve nothing, so it writes a line to stderr and exits, and the gunicorn master
starts a fresh one. One slow request (a big upload on a weak connection) never
triggers it while other threads still serve.

Outside gunicorn (tests, flask run) the thread is never started, so only the
cheap bookkeeping runs.
"""
from __future__ import annotations

import os
import threading
import time

from flask import Flask

_inflight: dict[int, tuple[float, str]] = {}
_lock = threading.Lock()
_started = False


def _hang_seconds() -> float:
    try:
        return float(os.environ.get("WATCHDOG_HANG_SECONDS", "120"))
    except ValueError:
        return 120.0


def _safe(value, limit: int) -> str:
    """Client-controlled text made safe for a log line: truncated, and control
    characters / non-ASCII escaped so it can't forge extra log lines."""
    return str(value)[:limit].encode("unicode_escape").decode("ascii")


def _touch(key: int) -> None:
    """Mark the request on thread `key` as making progress."""
    with _lock:
        entry = _inflight.get(key)
        if entry is not None:
            _inflight[key] = (time.monotonic(), entry[1])


def _body_deadline() -> float:
    try:
        return float(os.environ.get("REQUEST_BODY_DEADLINE_SECONDS", "300"))
    except ValueError:
        return 300.0


class _ProgressInput:
    """Wraps wsgi.input so every chunk of request body received counts as
    progress: a big upload on a slow link is not mistaken for a stuck handler,
    so it can't get the whole worker restarted.

    So a client trickling bytes on purpose can't hold a thread forever either,
    the body has a total deadline (REQUEST_BODY_DEADLINE_SECONDS, default 300).
    Past it, the read raises 408 and only that one request fails."""

    def __init__(self, stream, key: int):
        self._stream = stream
        self._key = key
        self._started = time.monotonic()
        self._deadline = _body_deadline()

    def _progress(self) -> None:
        if self._deadline > 0 and time.monotonic() - self._started > self._deadline:
            from werkzeug.exceptions import RequestTimeout
            raise RequestTimeout()
        _touch(self._key)

    def read(self, *args):
        data = self._stream.read(*args)
        self._progress()
        return data

    def readinto(self, buffer):
        # Werkzeug's LimitedStream reads the body through readinto when present.
        n = self._stream.readinto(buffer)
        self._progress()
        return n

    def readline(self, *args):
        data = self._stream.readline(*args)
        self._progress()
        return data

    def readlines(self, *args):
        data = self._stream.readlines(*args)
        self._progress()
        return data

    def __iter__(self):
        for line in self._stream:
            self._progress()
            yield line

    def __getattr__(self, name):
        return getattr(self._stream, name)


class _RequestTracker:
    """WSGI middleware: note when each request starts and when the app returns.

    The response body is streamed after the app returns, so a slow *client* does
    not count as a stuck request; a stuck *handler* does. Reading the request
    body refreshes the timestamp (see _ProgressInput)."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        key = threading.get_ident()
        label = (
            f"{_safe(environ.get('REQUEST_METHOD', '?'), 10)} "
            f"{_safe(environ.get('PATH_INFO', ''), 200)}"
        )
        if environ.get("wsgi.input") is not None:
            environ["wsgi.input"] = _ProgressInput(environ["wsgi.input"], key)
        with _lock:
            _inflight[key] = (time.monotonic(), label)
        try:
            return self.wsgi_app(environ, start_response)
        finally:
            with _lock:
                _inflight.pop(key, None)


def init_app(app: Flask) -> None:
    """Wrap the app so every request is tracked. Call last in create_app so this
    is the outermost layer."""
    app.wsgi_app = _RequestTracker(app.wsgi_app)


def stuck_requests(now: float, limit: float) -> list[tuple[float, str]]:
    """In-flight requests older than `limit` seconds, as (age, label)."""
    with _lock:
        return [(now - t0, label) for t0, label in _inflight.values() if now - t0 > limit]


def should_restart(stuck_count: int, threads: int) -> bool:
    """Restart only when no request thread is left to serve."""
    return threads > 0 and stuck_count >= threads


def _exit_hung(stuck: list[tuple[float, str]], limit: float) -> None:
    try:
        from app.services.notifications import sub_jobs_pending
        dropped = sub_jobs_pending()
    except Exception:  # noqa: BLE001
        dropped = -1
    detail = "; ".join(f"{label} ({age:.0f}s)" for age, label in stuck)
    msg = (
        f"[watchdog] CRITICAL all {len(stuck)} request threads stuck over {limit:.0f}s, "
        f"restarting worker pid {os.getpid()} (dropping {dropped} queued push "
        f"subscribe jobs): {detail}\n"
    )
    # Raw write, not logging: a stuck thread may hold a logging handler lock, and
    # waiting on it would hang the watchdog too.
    try:
        os.write(2, msg.encode("utf-8", "replace"))
    except OSError:
        pass
    # Hard exit: a stuck thread can't be interrupted, and a clean shutdown would
    # wait on it. The gunicorn master replaces this worker.
    os._exit(1)


def _loop(threads: int, limit: float, interval: float) -> None:
    while True:
        time.sleep(interval)
        stuck = stuck_requests(time.monotonic(), limit)
        if should_restart(len(stuck), threads):
            _exit_hung(stuck, limit)


def start(threads: int, interval: float = 10.0) -> None:
    """Start the watchdog thread in this worker (once). Call after fork, with the
    worker's request-thread count."""
    global _started
    limit = _hang_seconds()
    if _started or limit <= 0:
        return
    _started = True
    threading.Thread(
        target=_loop, args=(max(1, threads), limit, interval), name="watchdog", daemon=True
    ).start()
