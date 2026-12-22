# Loaded by the Dockerfile CMD (`gunicorn -c gunicorn.conf.py`, run from
# /app/backend). Server flags stay on that command line; this file only adds hooks.


def post_fork(server, worker):
    # Each worker gets its own hung-request watchdog (see app/watchdog.py).
    from app import watchdog

    watchdog.start(threads=worker.cfg.threads)
