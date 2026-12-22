"""Hung-worker watchdog: restart a gunicorn worker whose request threads are all stuck.

gunicorn's gthread worker only times out when its *main loop* stalls, so request
threads that block forever (a socket with no timeout, a lock, a dead upstream)
are never killed: once all of them are stuck, the site returns 502 for every
request while Railway still reports the service "Online". That happened in Dec
2026. Railway's healthcheck only runs during a deploy, so it can't catch it.

A WSGI middleware (outermost, so before_request hooks are covered too) records
each in-flight request. A daemon thread, started in each worker by gunicorn's
post_fork hook (backend/gunicorn.conf.py), checks them every few seconds and
tells two cases apart:

* A request still **reading its body** is waiting on the client, not stuck. If
  the client goes quiet for WATCHDOG_HANG_SECONDS, or the body takes longer than
  REQUEST_BODY_DEADLINE_SECONDS in total (default 300), the watchdog shuts the
  read side of that one client's socket. The blocked read returns, only that
  request fails, and the thread is free again. A client trickling bytes on
  purpose can't hold a thread, and can't get the worker restarted either.
* A request **in its handler** with no progress for WATCHDOG_HANG_SECONDS
  (default 120) is stuck. When EVERY request thread of the worker is stuck, the
  worker can serve nothing, so it writes a line to stderr and exits, and the
  gunicorn master starts a fresh one. One slow handler never triggers it.

Either setting at 0 turns that check off. Outside gunicorn (tests, flask run)
the thread is never started, so only the cheap bookkeeping runs.
"""
from __future__ import annotations

import os
import socket
import threading
import time

from flask import Flask

_lock = threading.Lock()
_started = False


class _Req:
    """One in-flight request. Fields are changed under _lock."""

    __slots__ = ("label", "last", "reading", "body_started", "sock", "cut")

    def __init__(self, label: str, now: float, sock=None):
        self.label = label
        self.last = now            # last sign of progress
        self.reading = False       # blocked reading the request body right now
        self.body_started: float | None = None  # when the first body read began
        self.sock = sock           # client socket (gunicorn only), to cut a slow body
        self.cut = False           # the watchdog shut its read side


_inflight: dict[int, _Req] = {}


def _env_seconds(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _hang_seconds() -> float:
    return _env_seconds("WATCHDOG_HANG_SECONDS", 120.0)


def _body_deadline() -> float:
    return _env_seconds("REQUEST_BODY_DEADLINE_SECONDS", 300.0)


def _safe(value, limit: int) -> str:
    """Client-controlled text made safe for a log line: truncated, and control
    characters / non-ASCII escaped so it can't forge extra log lines."""
    return str(value)[:limit].encode("unicode_escape").decode("ascii")


class _ProgressInput:
    """Wraps wsgi.input to mark when the request is blocked reading its body
    (the watchdog treats that as the client's slowness, not a stuck handler) and
    to fail the request once the watchdog has cut a too-slow body.

    Only the methods the WSGI spec requires of wsgi.input are wrapped. readinto
    is built on read(), because gunicorn's body stream has no readinto of its own
    and Werkzeug uses readinto whenever the stream offers it."""

    def __init__(self, stream, req: _Req):
        self._stream = stream
        self._req = req

    def _call(self, fn, *args):
        req = self._req
        with _lock:
            now = time.monotonic()
            if req.body_started is None:
                req.body_started = now
            req.reading = True
        try:
            result = fn(*args)
        finally:
            with _lock:
                req.reading = False
                req.last = time.monotonic()
        if req.cut:
            from werkzeug.exceptions import RequestTimeout
            raise RequestTimeout()
        return result

    def read(self, *args):
        return self._call(self._stream.read, *args)

    def readline(self, *args):
        return self._call(self._stream.readline, *args)

    def readlines(self, *args):
        return self._call(self._stream.readlines, *args)

    def readinto(self, buffer):
        data = self.read(len(buffer))
        n = len(data)
        buffer[:n] = data
        return n

    def __iter__(self):
        while True:
            line = self.readline()
            if not line:
                return
            yield line


class _RequestTracker:
    """WSGI middleware: register each request from the moment it arrives until
    the app returns. The response body is streamed after that, so a slow client
    downloading a response is never counted."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        key = threading.get_ident()
        label = (
            f"{_safe(environ.get('REQUEST_METHOD', '?'), 10)} "
            f"{_safe(environ.get('PATH_INFO', ''), 200)}"
        )
        req = _Req(label, time.monotonic(), environ.get("gunicorn.socket"))
        if environ.get("wsgi.input") is not None:
            environ["wsgi.input"] = _ProgressInput(environ["wsgi.input"], req)
        with _lock:
            _inflight[key] = req
        try:
            return self.wsgi_app(environ, start_response)
        finally:
            with _lock:
                _inflight.pop(key, None)


def init_app(app: Flask) -> None:
    """Wrap the app so every request is tracked. Call last in create_app so this
    is the outermost layer."""
    app.wsgi_app = _RequestTracker(app.wsgi_app)


def check(now: float, limit: float, body_deadline: float):
    """One watchdog pass.

    Returns (sockets_to_cut, stuck): the client sockets of too-slow request
    bodies (each marked cut, so it is only returned once), and (age, label) of
    handlers with no progress for over `limit` seconds."""
    to_cut = []
    stuck: list[tuple[float, str]] = []
    with _lock:
        for req in _inflight.values():
            if req.reading:
                too_quiet = limit > 0 and now - req.last > limit
                started = req.body_started if req.body_started is not None else req.last
                too_long = body_deadline > 0 and now - started > body_deadline
                if (too_quiet or too_long) and not req.cut:
                    req.cut = True
                    to_cut.append(req.sock)
                continue  # waiting on the client never counts toward a restart
            if limit > 0 and now - req.last > limit:
                stuck.append((now - req.last, req.label))
    return to_cut, stuck


def _cut(sock) -> None:
    """Shut the read side so a recv blocked on this slow client returns now."""
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RD)
    except OSError:
        pass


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


def _loop(threads: int, limit: float, body_deadline: float, interval: float) -> None:
    while True:
        time.sleep(interval)
        to_cut, stuck = check(time.monotonic(), limit, body_deadline)
        for sock in to_cut:
            _cut(sock)
        if should_restart(len(stuck), threads):
            _exit_hung(stuck, limit)


def start(threads: int, interval: float = 5.0) -> None:
    """Start the watchdog thread in this worker (once). Call after fork, with the
    worker's request-thread count."""
    global _started
    limit = _hang_seconds()
    body_deadline = _body_deadline()
    if _started or (limit <= 0 and body_deadline <= 0):
        return
    _started = True
    threading.Thread(
        target=_loop,
        args=(max(1, threads), limit, body_deadline, interval),
        name="watchdog",
        daemon=True,
    ).start()
