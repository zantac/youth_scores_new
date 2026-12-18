"""Penalties missed during play, in both products: entered, shown, and counted
in the penalty stats (scored = goals flagged is_penalty; shootouts left out)."""

import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_bulk_match_placement import _setup  # noqa: E402
from test_tla3bny_result_save import client, _match, _result  # noqa: E402,F401


# ── youthscores ──────────────────────────────────────────────────────────────

@pytest.fixture()
def ys():
    app, ctx, hdr = _setup()
    c = app.test_client()
    mid = ctx["match_id"]

    def call(method, path, body=None):
        return getattr(c, method)(path, json=body, headers=hdr)
    return app, ctx, mid, call


def test_youthscores_missed_penalty_entry_feed_and_profile(ys):
    app, ctx, mid, call = ys
    home, away = ctx["home_id"], ctx["away_id"]

    # Home's taker scores one penalty and misses another, saved by away's keeper.
    assert call("post", f"/api/admin/matches/{mid}/goals",
                {"team_id": home, "scorer": "هداف", "is_penalty": True, "minute": 10}).status_code == 201
    r = call("post", f"/api/admin/matches/{mid}/missed-penalties",
             {"team_id": home, "player": "هداف", "minute": 60,
              "outcome": "saved", "keeper": "حارس"})
    assert r.status_code == 201
    [mp] = r.get_json()["missed_penalties"]
    assert (mp["player"], mp["outcome"], mp["keeper"], mp["side"]) == ("هداف", "saved", "حارس", "home")
    assert call("patch", f"/api/admin/matches/{mid}",
                {"home_score": 1, "away_score": 0, "status": "completed"}).status_code == 200

    with app.app_context():
        from app.api import serializers
        from app.extensions import db
        from app.models import Match, Player

        row = serializers.competition_data(db.session.get(Match, mid).stage.competition_id)["matches"][0]
        assert row["home_pen_scored"] == ["هداف"]
        assert row["home_pen_missed"] == ["هداف"]
        assert row["away_pen_saves"] == ["حارس"] and row["home_pen_saves"] == []

        full = serializers.match_full(db.session.get(Match, mid))
        assert full["missed_penalties"][0]["keeper"] == "حارس"

        taker = Player.query.filter_by(full_name_ar="هداف").one()
        keeper = Player.query.filter_by(full_name_ar="حارس").one()
        assert serializers.player_full(taker)["penalties"] == {"scored": 1, "missed": 1, "saved": 0}
        assert serializers.player_full(keeper)["penalties"]["saved"] == 1

    # Switching to off target drops the keeper; a bad outcome is refused.
    r = call("patch", f"/api/admin/missed-penalties/{mp['id']}", {"outcome": "off_target"})
    assert r.status_code == 200
    assert r.get_json()["missed_penalties"][0]["keeper"] is None
    assert call("patch", f"/api/admin/missed-penalties/{mp['id']}",
                {"outcome": "wide"}).status_code == 400
    assert call("post", f"/api/admin/matches/{mid}/missed-penalties",
                {"team_id": 99999, "player": "x"}).status_code == 400

    # The teams can no longer be swapped while a missed penalty is recorded.
    assert call("patch", f"/api/admin/matches/{mid}",
                {"home_team_id": away, "away_team_id": home}).status_code == 400

    r = call("delete", f"/api/admin/missed-penalties/{mp['id']}")
    assert r.status_code == 200 and r.get_json()["missed_penalties"] == []


# ── tla3bny ──────────────────────────────────────────────────────────────────

def _seed_t3(db):
    from app.models import (
        Tla3bnyAcademy, Tla3bnyAgeCategory, Tla3bnyCompetition,
        Tla3bnyCompetitionAge, Tla3bnyCompetitionPlayer, Tla3bnyCompetitionTeam,
        Tla3bnyMatch, Tla3bnyPlayer, Tla3bnySeason, Tla3bnyTeam, Tla3bnyUser,
    )
    from app.services import tla3bny_auth as auth

    age = Tla3bnyAgeCategory(label="2011", sort_order=0)
    season = Tla3bnySeason(name="2026-2027")
    db.session.add_all([age, season])
    db.session.flush()
    ac = Tla3bnyAcademy(name="Ac", status="approved")
    db.session.add(ac)
    db.session.flush()
    a = Tla3bnyTeam(academy_id=ac.id, age_category_id=age.id, name="A")
    b = Tla3bnyTeam(academy_id=ac.id, age_category_id=age.id, name="B")
    db.session.add_all([a, b])
    db.session.flush()
    comp = Tla3bnyCompetition(name="Cup", season_id=season.id, status="active")
    db.session.add(comp)
    db.session.flush()
    db.session.add(Tla3bnyCompetitionAge(competition_id=comp.id, age_category_id=age.id))
    ea = Tla3bnyCompetitionTeam(competition_id=comp.id, team_id=a.id, age_category_id=age.id)
    eb = Tla3bnyCompetitionTeam(competition_id=comp.id, team_id=b.id, age_category_id=age.id)
    db.session.add_all([ea, eb])
    db.session.flush()
    match = Tla3bnyMatch(competition_id=comp.id, age_category_id=age.id,
                         home_team_id=a.id, away_team_id=b.id, status="scheduled")
    taker = Tla3bnyPlayer(name="Taker", dob=date(2011, 3, 1))
    keeper = Tla3bnyPlayer(name="Keeper", dob=date(2011, 5, 1))
    db.session.add_all([match, taker, keeper])
    db.session.flush()
    db.session.add_all([
        Tla3bnyCompetitionPlayer(competition_team_id=ea.id, player_id=taker.id, status="approved"),
        Tla3bnyCompetitionPlayer(competition_team_id=eb.id, player_id=keeper.id, status="approved"),
    ])
    admin = Tla3bnyUser(username="s", role="super_admin", status="active", password_hash="x")
    db.session.add(admin)
    db.session.commit()
    return {"comp_id": comp.id, "age_id": age.id, "match_id": match.id,
            "home": a.id, "away": b.id, "taker": taker.id, "keeper": keeper.id,
            "token": auth.generate_token(admin)}


def test_tla3bny_missed_penalty_saved_and_counted(client):
    app, db = client
    c = app.test_client()
    s = _seed_t3(db)
    goal = {"event_type": "goal", "team_id": s["home"], "player_id": s["taker"],
            "minute": 10, "is_penalty": True}
    miss = {"event_type": "missed_penalty", "team_id": s["home"], "player_id": s["taker"],
            "minute": 70, "penalty_outcome": "saved", "keeper_id": s["keeper"]}

    # A bad outcome, and a keeper from the taker's own side, are refused.
    assert _result(c, s, {"events": [{**miss, "penalty_outcome": "wide"}]}).status_code == 400
    assert _result(c, s, {"events": [{**miss, "keeper_id": s["taker"]}]}).status_code == 400

    r = _result(c, s, {"home_score": 1, "away_score": 0, "events": [goal, miss]})
    assert r.status_code == 200
    ev = next(e for e in _match(db, s).events if e.event_type == "missed_penalty")
    assert (ev.penalty_outcome, ev.keeper_id) == ("saved", s["keeper"])
    assert ev.to_dict()["keeper_name"] == "Keeper"

    from app.api.tla3bny.matches import _compute_analysis
    a = _compute_analysis(s["comp_id"], s["age_id"], None)
    [row] = a["penalties"]
    assert (row["player_name"], row["scored"], row["missed"]) == ("Taker", 1, 1)
    assert [r["player_name"] for r in a["penalty_saves"]] == ["Keeper"]
    assert a["penalty_totals"] == {"scored": 1, "missed": 1}
    # The miss is not a goal: the scorers board still shows one.
    assert a["top_scorers"][0]["count"] == 1

    p = c.get(f"/api/tla3bny/players/{s['taker']}/stats").get_json()
    assert p["penalties"] == {"scored": 1, "missed": 1, "saved": 0}
    k = c.get(f"/api/tla3bny/players/{s['keeper']}/stats").get_json()
    assert k["penalties"]["saved"] == 1

    # Off target drops any keeper sent with it.
    _result(c, s, {"events": [{**miss, "penalty_outcome": "off_target"}]})
    ev = next(e for e in _match(db, s).events if e.event_type == "missed_penalty")
    assert (ev.penalty_outcome, ev.keeper_id) == ("off_target", None)
