"""GET /matches?order=asc keeps dateless (postponed, date TBD) fixtures.

Competition, team and manage pages list oldest first; a fixture whose date was
cleared must still appear (last), or a postponed round vanishes from the site
and organizers can't reach it to set the new date. The home feed's from/to
window still leaves dateless fixtures out.
"""

from datetime import date

from tests.test_tla3bny_bulk_matches import _seed, client  # noqa: F401


def _set_dates(db, s, d1, d2):
    from app.models import Tla3bnyMatch
    db.session.get(Tla3bnyMatch, s["m1"]).date = d1
    db.session.get(Tla3bnyMatch, s["m2"]).date = d2
    db.session.commit()


def test_asc_keeps_dateless_matches_last(client):  # noqa: F811
    app, db = client
    s = _seed(db)
    _set_dates(db, s, None, date(2027, 1, 5))
    r = app.test_client().get("/api/tla3bny/matches?order=asc")
    assert r.status_code == 200
    assert [m["id"] for m in r.get_json()] == [s["m2"], s["m1"]]


def test_date_window_still_skips_dateless(client):  # noqa: F811
    app, db = client
    s = _seed(db)
    _set_dates(db, s, None, date(2027, 1, 5))
    r = app.test_client().get("/api/tla3bny/matches?order=asc&from=2027-01-01")
    assert [m["id"] for m in r.get_json()] == [s["m2"]]
