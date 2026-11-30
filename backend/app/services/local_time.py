"""Local (Cairo) time for both products. The server runs on UTC, which is still
on yesterday's date for the first hours of a Cairo day."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from flask import current_app

DEFAULT_TZ = "Africa/Cairo"


def now_local() -> datetime:
    """The current naive local time — comparable with a match's local date + time."""
    tz = current_app.config.get("TLA3BNY_TIMEZONE") or DEFAULT_TZ
    return datetime.now(ZoneInfo(tz)).replace(tzinfo=None)


def today_local() -> date:
    return now_local().date()
