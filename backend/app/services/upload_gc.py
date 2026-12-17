"""Free storage held by uploads nothing points to any more.

Every upload (both apps) is stored under a random ``<32 hex>.<ext>`` name, so
that name is a reliable fingerprint. A file is "still in use" if that name
appears anywhere in the database — any text or JSON column of any table. The
check is deliberately broad: rows share paths (a cloned competition reuses its
organizer photo, an admin can paste an existing URL), and some live inside JSON
(galleries, academy photos). Matching on the name catches every form it's stored
in: ``uploads/<name>``, a full ``https://…/uploads/<name>`` URL, or an S3 URL.

Two users of this:
  * ``delete_if_unused`` — called right after a photo is replaced, so the old
    file goes as soon as nothing references it.
  * ``find_orphans`` — the ``flask cleanup-uploads`` sweep for files already
    left behind (older replacements, uploads whose form was never saved).
"""

from __future__ import annotations

import logging
import os
import re
import time

import sqlalchemy as sa
from flask import current_app

from app.extensions import db
from app.services import storage

log = logging.getLogger(__name__)

_EXTS = "jpg|jpeg|png|gif|webp|pdf"
_NAME_RE = re.compile(rf"^[0-9a-f]{{32}}\.(?:{_EXTS})$")
_FIND_RE = re.compile(rf"[0-9a-f]{{32}}\.(?:{_EXTS})", re.IGNORECASE)
_TOKEN_LEN = 32 + 1 + 3  # shortest possible stored name ("<hex>.jpg")


def upload_name(path: str | None) -> str | None:
    """The stored filename of an upload path/URL, or None if it isn't one of
    ours (empty, an external link, a hand-named file). Only names this returns
    are ever deleted."""
    if not path:
        return None
    name = str(path).split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1].lower()
    return name if _NAME_RE.match(name) else None


def _text_columns():
    """Every column that could hold an upload path: strings long enough to fit
    one, text, and JSON. Enums are strings to SQLAlchemy but never hold paths."""
    for table in db.Model.metadata.sorted_tables:
        for col in table.columns:
            t = col.type
            if isinstance(t, sa.Enum):
                continue
            if isinstance(t, sa.JSON):
                yield col
            elif isinstance(t, sa.String):
                # sa.Text subclasses String with length None (unbounded).
                if t.length is None or t.length >= _TOKEN_LEN:
                    yield col


def is_referenced(name: str) -> bool:
    """True if ``name`` appears in any row of any text/JSON column."""
    pattern = f"%{name}%"  # hex + "." + letters: no LIKE wildcards to escape
    for col in _text_columns():
        hit = db.session.execute(
            sa.select(sa.literal(1))
            .select_from(col.table)
            .where(sa.cast(col, sa.Text).like(pattern))
            .limit(1)
        ).first()
        if hit is not None:
            return True
    return False


def _local_files(name: str) -> list[str]:
    folder = current_app.config["UPLOAD_FOLDER"]
    return [os.path.join(folder, name), os.path.join(folder, "private", name)]


def _remove(path: str, name: str) -> None:
    for fp in _local_files(name):
        try:
            os.remove(fp)
        except FileNotFoundError:
            pass
    if storage.is_remote(path) and storage.s3_enabled():
        storage.delete_file(path)


def delete_if_unused(path: str | None) -> bool:
    """Delete a replaced upload once nothing references it. Call AFTER the
    commit that stopped pointing at it, so a rolled-back save never loses the
    file it still shows. Best effort: never raises — a stray file must not fail
    the save that replaced it (the cleanup sweep catches anything missed).
    Returns True if the file was deleted."""
    name = upload_name(path)
    if name is None:
        return False
    try:
        if is_referenced(name):
            return False
        _remove(path, name)
        return True
    except Exception:  # noqa: BLE001 - see docstring
        log.warning("could not delete replaced upload %s", name, exc_info=True)
        return False


def delete_dropped(before, after) -> int:
    """Delete the uploads in ``before`` that are not in ``after`` (and not used
    anywhere else) — for galleries and other multi-image fields, where an edit
    can drop some images and keep others. Accepts paths/URLs or None entries.
    Returns how many were deleted."""
    kept = {upload_name(p) for p in after if p}
    gone: dict[str, str] = {}
    for p in before:
        name = upload_name(p)
        if name and name not in kept:
            gone.setdefault(name, p)
    return sum(delete_if_unused(p) for p in gone.values())


def referenced_names() -> set[str]:
    """Every upload name mentioned anywhere in the database."""
    found: set[str] = set()
    for col in _text_columns():
        rows = db.session.execute(
            sa.select(sa.cast(col, sa.Text)).where(col.isnot(None))
        ).scalars()
        for value in rows:
            if value and len(value) >= _TOKEN_LEN:
                found.update(m.lower() for m in _FIND_RE.findall(value))
    return found


def find_orphans(min_age_hours: float = 24) -> tuple[list[tuple[str, int]], int]:
    """Local upload files that nothing in the database points to.

    Returns ``([(file path, size in bytes), …], number of files kept in use)``.
    Files newer than ``min_age_hours`` are never listed: the youthscores admin
    uploads a photo first and saves the form after, so a fresh file may simply
    not be saved yet. Only ``<32 hex>.<ext>`` names are considered."""
    folder = current_app.config["UPLOAD_FOLDER"]
    cutoff = time.time() - min_age_hours * 3600
    candidates: list[tuple[str, str]] = []
    for sub in (folder, os.path.join(folder, "private")):
        if not os.path.isdir(sub):
            continue
        for entry in os.scandir(sub):
            if entry.is_file() and _NAME_RE.match(entry.name):
                candidates.append((entry.name, entry.path))
    if not candidates:
        return [], 0

    used = referenced_names()
    orphans: list[tuple[str, int]] = []
    kept = 0
    for name, fp in candidates:
        if name in used:
            kept += 1
            continue
        st = os.stat(fp)
        if st.st_mtime > cutoff:
            kept += 1
            continue
        orphans.append((fp, st.st_size))
    return orphans, kept
