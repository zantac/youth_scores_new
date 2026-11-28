"""The public venue page: /api/venues/<id>, the venue on match payloads (clean
directory name + venue_id once linked), venues in search, the sitemap and the
share preview."""

import os
import tempfile
from datetime import date, datetime

os.environ.setdefault("FLASK_ENV", "development")

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db


def _setup():
    """Two matches at one linked venue (one played 2–1, one upcoming) plus an
    unlinked match typed with a misspelling. Returns (app, ids)."""
    tmpdb = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmpdb.close()
    _orig = DevelopmentConfig.SQLALCHEMY_DATABASE_URI
    DevelopmentConfig.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmpdb.name}"
    try:
        app = create_app("development")
    finally:
        DevelopmentConfig.SQLALCHEMY_DATABASE_URI = _orig
    with app.app_context():
        from app.models import (AgeGroup, Club, Competition, CompetitionTeam, Match,
                                Season, Stage, Team, Venue)
        from app.services import cache

        cache.clear()
        db.create_all()
        ag = AgeGroup(name_ar="تحت 17", name_en="U17", oldest_birth_year=2009)
        c1, c2 = Club(name_ar="الأهلي"), Club(name_ar="الزمالك")
        db.session.add_all([ag, c1, c2])
        db.session.flush()
        home, away = Team(club_id=c1.id, age_group_id=ag.id), Team(club_id=c2.id, age_group_id=ag.id)
        season = Season(name_ar="2026", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
        db.session.add_all([home, away, season])
        db.session.flush()
        comp = Competition(season_id=season.id, age_group_id=ag.id, code="c1", name_ar="الدوري")
        db.session.add(comp)
        db.session.flush()
        stage = Stage(competition_id=comp.id, stage_order=1, type="league")
        db.session.add_all([stage, CompetitionTeam(competition_id=comp.id, team_id=home.id),
                            CompetitionTeam(competition_id=comp.id, team_id=away.id)])
        v = Venue(name_ar="استاد السلام", url="https://maps.example/salam")
        other = Venue(name_ar="ملعب فاضي")
        db.session.add_all([v, other])
        db.session.flush()
        played = Match(stage_id=stage.id, home_team_id=home.id, away_team_id=away.id,
                       status="completed", home_score=2, away_score=1,
                       match_date=datetime(2026, 3, 1, 15, 0), venue_ar="استاد السلم", venue_id=v.id)
        upcoming = Match(stage_id=stage.id, home_team_id=away.id, away_team_id=home.id,
                         status="scheduled", match_date=datetime(2026, 9, 1, 15, 0),
                         venue_ar="استاد السلام", venue_id=v.id)
        unlinked = Match(stage_id=stage.id, home_team_id=home.id, away_team_id=away.id,
                         status="scheduled", match_date=datetime(2026, 10, 1, 15, 0),
                         venue_ar="ملعب مجهول")
        deleted = Match(stage_id=stage.id, home_team_id=away.id, away_team_id=home.id,
                        status="completed", home_score=9, away_score=9,
                        match_date=datetime(2026, 4, 1, 15, 0), venue_id=v.id,
                        deleted_at=datetime(2026, 4, 2))
        db.session.add_all([played, upcoming, unlinked, deleted])
        db.session.commit()
        ids = dict(venue=v.id, other=other.id, comp=comp.id, played=played.id,
                   unlinked=unlinked.id, home=home.id)
    return app, ids


def test_venue_page_payload():
    app, ids = _setup()
    r = app.test_client().get(f"/api/venues/{ids['venue']}")
    assert r.status_code == 200, r.data
    d = r.get_json()
    assert d["name"]["ar"] == "استاد السلام" and d["url"] == "https://maps.example/salam"
    # The soft-deleted 9–9 match is excluded everywhere.
    assert d["stats"] == {"matches": 2, "played": 1, "goals": 3, "avg_goals": 3.0,
                          "competitions": 1, "teams": 2}
    assert [m["status"] for m in d["matches"]] == ["upcoming", "completed"]  # newest first
    assert d["competitions"][0]["id"] == ids["comp"]
    assert d["competitions"][0]["season"]["name"]["ar"] == "2026"
    assert {t["matches"] for t in d["top_teams"]} == {2}


def test_venue_with_no_matches_and_unknown_venue():
    app, ids = _setup()
    c = app.test_client()
    d = c.get(f"/api/venues/{ids['other']}").get_json()
    assert d["stats"]["matches"] == 0 and d["stats"]["avg_goals"] is None and d["matches"] == []
    assert c.get("/api/venues/99999").status_code == 404


def test_linked_matches_show_the_clean_name_and_id_everywhere():
    app, ids = _setup()
    c = app.test_client()
    with app.app_context():
        from app.api import serializers
        comp = serializers.competition_data(ids["comp"])
        feed = serializers.all_matches("http://x", limit=50)["matches"]
    by_id = {m["match_id"]: m for m in comp["matches"]}
    # Typed with a typo, but linked → the directory's spelling + its id.
    assert by_id[str(ids["played"])]["venue"] == "استاد السلام"
    assert by_id[str(ids["played"])]["venue_id"] == str(ids["venue"])
    # Unlinked → typed text, no id.
    assert by_id[str(ids["unlinked"])]["venue"] == "ملعب مجهول"
    assert by_id[str(ids["unlinked"])]["venue_id"] is None
    assert {m["venue_id"] for m in feed} == {str(ids["venue"]), None}

    full = c.get(f"/api/matches/{ids['played']}").get_json()
    assert full["venue"] == "استاد السلام" and full["venue_id"] == ids["venue"]
    assert c.get(f"/api/matches/{ids['unlinked']}").get_json()["venue_id"] is None


def test_config_venues_carry_match_counts():
    app, ids = _setup()
    venues = app.test_client().get("/api/data").get_json()["venues"]
    counts = {int(v["venue_id"]): v["matches"] for v in venues}
    assert counts == {ids["venue"]: 2, ids["other"]: 0}


def test_search_finds_venues_with_spelling_folding():
    app, ids = _setup()
    d = app.test_client().get("/api/search?q=استاد السلام").get_json()
    assert [v["id"] for v in d["venues"]] == [ids["venue"]]
    assert d["venues"][0]["matches"] == 2
    # Alef/ta-marbuta variants still match.
    assert app.test_client().get("/api/search?q=إستاد").get_json()["venues"][0]["id"] == ids["venue"]
    assert app.test_client().get("/api/search?q=x").get_json()["venues"] == []


def test_sitemap_lists_venues_and_share_meta():
    app, ids = _setup()
    c = app.test_client()
    assert "/sitemap-venue-1.xml" in c.get("/sitemap.xml").get_data(as_text=True)
    assert f"/venue/{ids['venue']}/</loc>" in c.get("/sitemap-venue-1.xml").get_data(as_text=True)
    with app.app_context():
        from app import _venue_share_meta
        meta = _venue_share_meta(ids["venue"])
        assert meta["title"] == "استاد السلام"
        assert meta["description"].startswith("2 ")
        assert meta["jsonld_extra"]["hasMap"] == "https://maps.example/salam"
        assert _venue_share_meta(99999) is None
