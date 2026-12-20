"""Each assist stays tied to its own goal (related_event_id), even when the
goals have no minute — the match page used to pair by team + minute, so every
goal without a minute showed the first assist."""

import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))
from test_tla3bny_result_save import _result, _seed  # noqa: E402
from test_tla3bny_result_save import client  # noqa: E402,F401 (fixture)


def _players(db, team_id, *names):
    """Approved players on the home team's entry, so the save accepts them."""
    from app.models import Tla3bnyCompetitionPlayer, Tla3bnyCompetitionTeam, Tla3bnyPlayer
    entry = Tla3bnyCompetitionTeam.query.filter_by(team_id=team_id).one()
    ps = [Tla3bnyPlayer(name=n, dob=date(2011, 1, 1)) for n in names]
    db.session.add_all(ps)
    db.session.flush()
    db.session.add_all([Tla3bnyCompetitionPlayer(
        competition_team_id=entry.id, player_id=p.id, status="approved") for p in ps])
    db.session.commit()
    return [p.id for p in ps]


def test_assists_keep_their_goals_without_minutes(client):  # noqa: F811
    app, db = client
    s = _seed(db)
    from app.models import Tla3bnyMatch
    team = db.session.get(Tla3bnyMatch, s["match_id"]).home_team_id
    g1, a1, g2, a2 = _players(db, team, "G1", "A1", "G2", "A2")
    ev = lambda **k: {"team_id": team, "is_extra_time": False, **k}  # noqa: E731
    # The page's ids: goal 101 + its assist, goal 102 + its assist. No minutes.
    body = {"home_score": 2, "away_score": 0, "events": [
        ev(event_type="goal", player_id=g1, temp_id=101),
        ev(event_type="assist", player_id=a1, related_temp_id=101),
        ev(event_type="goal", player_id=g2, temp_id=102),
        ev(event_type="assist", player_id=a2, related_temp_id=102),
    ]}
    c = app.test_client()
    r = _result(c, s, body)
    assert r.status_code == 200, r.get_json()
    out = r.get_json()["events"]
    goal_by_player = {e["player_id"]: e["id"] for e in out if e["event_type"] == "goal"}
    linked = {e["player_id"]: e["related_event_id"] for e in out if e["event_type"] == "assist"}
    assert linked == {a1: goal_by_player[g1], a2: goal_by_player[g2]}

    # Saving the returned list again (as the page does, with the new ids) keeps
    # the links pointing at the re-created goals.
    again = [
        {**{k: e[k] for k in ("event_type", "team_id", "player_id", "is_extra_time")},
         "temp_id": e["id"] if e["event_type"] == "goal" else None,
         "related_temp_id": e["related_event_id"] if e["event_type"] == "assist" else None,
         "result_version": None}
        for e in out
    ]
    r = _result(c, s, {"home_score": 2, "away_score": 0, "events": again,
                       "result_version": r.get_json()["result_version"]})
    assert r.status_code == 200, r.get_json()
    out = r.get_json()["events"]
    goal_by_player = {e["player_id"]: e["id"] for e in out if e["event_type"] == "goal"}
    linked = {e["player_id"]: e["related_event_id"] for e in out if e["event_type"] == "assist"}
    assert linked == {a1: goal_by_player[g1], a2: goal_by_player[g2]}
