"""A club's short name (services.short_names): typed by the admin, else trimmed."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_admin_validation import _Site  # noqa: E402

from app.extensions import db  # noqa: E402
from app.services.short_names import trim_name  # noqa: E402


@pytest.mark.parametrize("full, short", [
    ("الو ايجيبت - جي اف سي", "الو ايجيبت"),
    ("نادي الداخلية", "الداخلية"),
    ("م.ش زينهم", "زينهم"),
    ("مركز شباب الجزيرة", "الجزيرة"),
    ("بيراميدز اف سي", "بيراميدز"),
    # Nothing safe to drop: both words are the name.
    ("المقاولون العرب", "المقاولون العرب"),
    ("المصرية للاتصالات", "المصرية للاتصالات"),
    # A prefix alone is the whole name; keep it rather than return nothing.
    ("نادي", "نادي"),
])
def test_trim_arabic(full, short):
    assert trim_name(full, arabic=True) == short


def test_trim_english():
    assert trim_name("Al Ahly SC", arabic=False) == "Al Ahly"
    assert trim_name("El Gounah FC", arabic=False) == "El Gounah"
    assert trim_name("Wadi Degla", arabic=False) == "Wadi Degla"
    assert trim_name(None, arabic=False) is None


def _team_short_name(site):
    from app.api.serializers import competition_data
    with site.app.app_context():
        d = competition_data(site.comp)
        return next(t for t in d["teams"] if t["team_id"] == str(site.ctx["home_id"]))["short_name"]


def test_competition_data_uses_typed_short_name_else_trims():
    site = _Site()
    with site.app.app_context():
        from app.models import Club, Team
        club = db.session.get(Club, db.session.get(Team, site.ctx["home_id"]).club_id)
        club.name_ar, club.name_en = "نادي الداخلية", "Dakhleya SC"
        db.session.commit()
        cid = club.id

    assert _team_short_name(site) == {"ar": "الداخلية", "en": "Dakhleya"}

    r = site.call("patch", f"/api/admin/clubs/{cid}", short_name_ar="الداخلية ٢", short_name_en="")
    assert r.status_code == 200
    assert r.get_json()["club"]["short_name_ar"] == "الداخلية ٢"
    # The typed Arabic one wins; the cleared English one falls back to trimming.
    assert _team_short_name(site) == {"ar": "الداخلية ٢", "en": "Dakhleya"}


def test_short_name_longer_than_column_is_refused():
    site = _Site()
    with site.app.app_context():
        from app.models import Team
        cid = db.session.get(Team, site.ctx["home_id"]).club_id
    r = site.call("patch", f"/api/admin/clubs/{cid}", short_name_ar="ا" * 41)
    assert r.status_code == 400
    r = site.call("post", "/api/admin/clubs", name_ar="نادٍ", short_name_en="x" * 41)
    assert r.status_code == 400
