"""Venue booking contact: the manager's name and WhatsApp, saved by admins and
served to both clients as a wa.me link carrying the youthscores referral."""

from urllib.parse import parse_qs, urlparse

import pytest

from app.services.venue_contact import InvalidNumber, normalize_whatsapp
from tests.test_venue_cleanup import _setup


@pytest.mark.parametrize("raw, want", [
    ("01012345678", "201012345678"),        # local Egyptian form
    ("+20 101 234 5678", "201012345678"),
    ("00201012345678", "201012345678"),
    ("966501234567", "966501234567"),       # already international
    ("", None), ("   ", None), (None, None),
])
def test_normalize_whatsapp(raw, want):
    assert normalize_whatsapp(raw) == want


@pytest.mark.parametrize("raw", ["123", "abc", "0123", "1" * 16])
def test_normalize_whatsapp_rejects_non_numbers(raw):
    with pytest.raises(InvalidNumber):
        normalize_whatsapp(raw)


def test_admin_saves_contact_and_public_gets_referral_link():
    app, ids, hdr = _setup()
    c = app.test_client()
    r = c.patch(f"/api/admin/venues/{ids['v1']}", headers=hdr,
                json={"manager_name": " كابتن أحمد ", "manager_whatsapp": "010-1234-5678"})
    assert r.status_code == 200, r.data
    assert r.get_json()["venue"]["manager_name"] == "كابتن أحمد"
    assert r.get_json()["venue"]["manager_whatsapp"] == "201012345678"

    d = c.get(f"/api/venues/{ids['v1']}", headers={"Cache-Control": "no-store"}).get_json()
    assert d["manager_name"] == "كابتن أحمد"
    u = urlparse(d["whatsapp_url"])
    assert (u.netloc, u.path) == ("wa.me", "/201012345678")
    text = parse_qs(u.query)["text"][0]
    assert "YouthScores" in text and "بلاك ستار 2" in text
    assert f"https://www.youthscores.org/venue/{ids['v1']}/" in text

    # The config feed's venue list carries it too; a venue without one is null.
    with app.app_context():
        from app.api import serializers
        venues = {v["venue_id"]: v for v in serializers._venue_list()}
    assert venues[str(ids["v1"])]["whatsapp_url"] == d["whatsapp_url"]
    assert venues[str(ids["v2"])]["whatsapp_url"] is None


def test_missing_key_leaves_it_and_empty_clears_it():
    app, ids, hdr = _setup()
    c = app.test_client()
    c.patch(f"/api/admin/venues/{ids['v1']}", headers=hdr,
            json={"manager_name": "أحمد", "manager_whatsapp": "01012345678"})
    v = c.patch(f"/api/admin/venues/{ids['v1']}", headers=hdr,
                json={"url": "https://maps.example/x"}).get_json()["venue"]
    assert v["manager_whatsapp"] == "201012345678" and v["manager_name"] == "أحمد"
    v = c.patch(f"/api/admin/venues/{ids['v1']}", headers=hdr,
                json={"manager_name": "", "manager_whatsapp": ""}).get_json()["venue"]
    assert v["manager_whatsapp"] is None and v["manager_name"] is None


def test_bad_number_is_refused_on_create_and_edit():
    app, ids, hdr = _setup()
    c = app.test_client()
    r = c.post("/api/admin/venues", headers=hdr,
               json={"name_ar": "ملعب", "manager_whatsapp": "123"})
    assert r.status_code == 400
    r = c.patch(f"/api/admin/venues/{ids['v1']}", headers=hdr, json={"manager_whatsapp": "abc"})
    assert r.status_code == 400
    r = c.post("/api/admin/venues", headers=hdr,
               json={"name_ar": "ملعب", "manager_name": "علي", "manager_whatsapp": "01112345678"})
    assert r.status_code == 201


def test_merge_carries_the_contact_as_a_pair():
    app, ids, hdr = _setup()
    c = app.test_client()
    c.patch(f"/api/admin/venues/{ids['v2']}", headers=hdr,
            json={"manager_name": "أحمد", "manager_whatsapp": "01012345678"})
    r = c.post(f"/api/admin/venues/{ids['v2']}/merge", headers=hdr, json={"into": ids["v1"]})
    v = r.get_json()["venue"]
    assert (v["manager_name"], v["manager_whatsapp"]) == ("أحمد", "201012345678")
