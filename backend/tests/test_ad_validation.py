"""Ad saves: bad links, phones and dates are refused with a message; the
public feed carries start_date so clients can hide an ad that hasn't started."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_bulk_match_placement import _setup  # noqa: E402

from app.extensions import db  # noqa: E402


@pytest.fixture
def s():
    app, _, hdr = _setup()

    class S:
        pass
    s = S()
    s.app, s.hdr, s.c = app, hdr, app.test_client()
    return s


def _create(s, **body):
    return s.c.post("/api/admin/ads", headers=s.hdr, json={"name": "x", **body})


@pytest.mark.parametrize("body", [
    {"link": "javascript:alert(1)"},
    {"link": "not a link"},
    {"facebook_link": "fb page"},
    {"image": "photo.jpg"},
    {"mobile_number": "call me"},
    {"whatsapp_number": "012"},
    {"start_date": "2026-13-40"},
    {"start_date": "2026-12-20", "expire_date": "2026-12-10"},
])
def test_bad_fields_are_refused(s, body):
    r = _create(s, **body)
    assert r.status_code == 400
    assert r.get_json()["error"]


@pytest.mark.parametrize("body", [
    {"link": "https://example.com/x?y=1"},
    {"link": "example.com/page"},
    {"link": "https://wa.me/201012345678?text=hi"},
    {"link": "tel:+201012345678"},
    {"image": "https://res.cloudinary.com/x/y.jpg"},
    {"mobile_number": "+20 101 234 5678"},
    {"start_date": "2026-12-10", "expire_date": "2026-12-10"},
])
def test_good_fields_save(s, body):
    assert _create(s, **body).status_code == 201


def test_arabic_digits_become_ascii(s):
    r = _create(s, whatsapp_number="٠١٠١٢٣٤٥٦٧٨")
    assert r.get_json()["ad"]["whatsapp_number"] == "01012345678"


def test_edit_checks_only_the_fields_sent(s):
    from app.models import Ad
    with s.app.app_context():
        ad = Ad(name="old", link="bad old link")  # saved before the check existed
        db.session.add(ad)
        db.session.commit()
        aid = ad.id
    url = f"/api/admin/ads/{aid}"
    assert s.c.patch(url, headers=s.hdr, json={"active": False}).status_code == 200
    assert s.c.patch(url, headers=s.hdr, json={"link": "still bad"}).status_code == 400
    # A refused edit changes nothing, including fields sent alongside it.
    s.c.patch(url, headers=s.hdr, json={"name": "new", "link": "still bad"})
    with s.app.app_context():
        assert db.session.get(Ad, aid).name == "old"
    # Moving only the start past the existing end is caught too.
    s.c.patch(url, headers=s.hdr, json={"expire_date": "2026-12-10"})
    assert s.c.patch(url, headers=s.hdr,
                     json={"start_date": "2026-12-20"}).status_code == 400


def test_feed_carries_start_date(s):
    from app.api import serializers
    from app.models import Ad
    _create(s, start_date="2026-12-10")
    with s.app.app_context():
        ad = serializers._ad(Ad.query.one())
    assert ad["start_date"] == "2026-12-10"
