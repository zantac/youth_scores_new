"""Booking contact for a venue: the person who rents it out and their WhatsApp.

The chat link is built here, once, so the website and the Android app open the
same prefilled message. The message says the visitor came from youthscores, so
a venue manager can tell where their bookings come from.
"""

import re
from urllib.parse import quote

from flask import current_app

_DEFAULT_SITE = "https://www.youthscores.org"
_EGYPT_CC = "20"


class InvalidNumber(ValueError):
    pass


def normalize_whatsapp(raw: str | None) -> str | None:
    """A WhatsApp number as wa.me wants it: international digits, no "+".

    Admins type Egyptian numbers the local way (010…), so a leading trunk 0 is
    swapped for Egypt's code. "+20…" and "0020…" both become "20…". Empty input
    clears the number; anything that can't be a phone number raises.
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    digits = re.sub(r"\D", "", s)
    if digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = _EGYPT_CC + digits[1:]
    # E.164 allows at most 15 digits; under 10 can't be a reachable mobile.
    if not 10 <= len(digits) <= 15:
        raise InvalidNumber(digits)
    return digits


def _site_url() -> str:
    # The message goes to someone outside the site, so it always names the
    # public domain, not whatever host served this request.
    return (current_app.config.get("PUBLIC_SITE_URL") or _DEFAULT_SITE).rstrip("/")


def referral_message(venue) -> str:
    name = venue.name_ar or venue.name_en or ""
    return (
        f"السلام عليكم، وصلت لحضرتك عن طريق موقع YouthScores (يوث سكورز).\n"
        f"حابب أستفسر عن حجز ملعب {name}.\n"
        f"{_site_url()}/venue/{venue.id}/"
    )


def whatsapp_url(venue) -> str | None:
    """wa.me link with the youthscores referral message, or None without a number."""
    if not venue.manager_whatsapp:
        return None
    return f"https://wa.me/{venue.manager_whatsapp}?text={quote(referral_message(venue))}"


def public_fields(venue) -> dict:
    """The booking contact as both clients read it (additive keys)."""
    return {
        "manager_name": venue.manager_name,
        "whatsapp_url": whatsapp_url(venue),
    }
