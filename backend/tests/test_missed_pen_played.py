"""A missed penalty means the taker (and the keeper who saved it) took part in
the match: it counts for the scorers' tie-break, the feed's played lists, and
the player's own appearances, even when no lineup was entered."""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_missed_penalties import _seed_t3, ys  # noqa: E402,F401
from test_tla3bny_result_save import client, _result  # noqa: E402,F401


def test_youthscores_missed_penalty_counts_as_played(ys):
    app, ctx, mid, call = ys
    home = ctx["home_id"]
    assert call("post", f"/api/admin/matches/{mid}/missed-penalties",
                {"team_id": home, "player": "منفذ", "outcome": "saved",
                 "keeper": "حارس"}).status_code == 201
    assert call("patch", f"/api/admin/matches/{mid}",
                {"home_score": 0, "away_score": 0, "status": "completed"}).status_code == 200

    with app.app_context():
        from app.api import serializers
        from app.extensions import db
        from app.models import Match, Player

        m = db.session.get(Match, mid)
        row = serializers.competition_data(m.stage.competition_id)["matches"][0]
        assert row["home_played"] == ["منفذ"]
        assert row["away_played"] == ["حارس"]

        for name, side in (("منفذ", m.home_team_id), ("حارس", m.away_team_id)):
            full = serializers.player_full(Player.query.filter_by(full_name_ar=name).one())
            assert full["appearances"] == 1, name
            [pm] = full["matches"]
            assert pm["side"] == ("home" if side == m.home_team_id else "away"), name


def test_tla3bny_missed_penalty_counts_for_the_tiebreak(client):
    app, db = client
    c = app.test_client()
    s = _seed_t3(db)
    from app.models import Tla3bnyMatch, Tla3bnyPlayer
    from app.api.tla3bny.matches import _compute_analysis

    # A second match where the taker only misses a penalty (no lineup).
    first = db.session.get(Tla3bnyMatch, s["match_id"])
    second = Tla3bnyMatch(competition_id=first.competition_id, age_category_id=first.age_category_id,
                          home_team_id=s["home"], away_team_id=s["away"], status="scheduled")
    db.session.add(second)
    # A rival scorer (Zed) level on goals, who played one match.
    from app.models import Tla3bnyCompetitionPlayer, Tla3bnyCompetitionTeam
    rival = Tla3bnyPlayer(name="Zed")
    db.session.add(rival)
    db.session.flush()
    ea = Tla3bnyCompetitionTeam.query.filter_by(team_id=s["home"]).one()
    db.session.add(Tla3bnyCompetitionPlayer(competition_team_id=ea.id, player_id=rival.id,
                                            status="approved"))
    db.session.commit()

    goal = lambda pid: {"event_type": "goal", "team_id": s["home"], "player_id": pid, "minute": 5}  # noqa: E731
    assert _result(c, s, {"home_score": 2, "away_score": 0,
                          "events": [goal(s["taker"]), goal(rival.id)]}).status_code == 200
    s2 = {**s, "match_id": second.id}
    assert _result(c, s2, {"home_score": 0, "away_score": 0, "events": [{
        "event_type": "missed_penalty", "team_id": s["home"], "player_id": s["taker"],
        "penalty_outcome": "off_target"}]}).status_code == 200

    # Both scored once; Taker played two matches, Zed one, so Zed leads even
    # though alphabetically he would come second.
    board = _compute_analysis(s["comp_id"], s["age_id"], None)["top_scorers"]
    assert [r["player_name"] for r in board] == ["Zed", "Taker"]
