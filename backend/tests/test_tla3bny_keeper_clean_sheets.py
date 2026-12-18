"""tla3bny clean sheets go to the goalkeeper: the starter in his team's GK
slot, when the opponent scored nothing (extra time counts, a shootout
doesn't). Shown on the /analysis board and on the keeper's own stats."""

import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))
from test_tla3bny_result_save import client  # noqa: E402,F401


def _seed(db):
    from app.models import (
        Tla3bnyAcademy, Tla3bnyAgeCategory, Tla3bnyCompetition, Tla3bnyLineup,
        Tla3bnyLineupSlot, Tla3bnyMatch, Tla3bnyPlayer, Tla3bnySeason, Tla3bnyTeam,
    )
    age = Tla3bnyAgeCategory(label="2012", sort_order=0)
    season = Tla3bnySeason(name="2026")
    db.session.add_all([age, season])
    db.session.flush()
    ac = Tla3bnyAcademy(name="Ac", status="approved")
    db.session.add(ac)
    db.session.flush()
    h = Tla3bnyTeam(academy_id=ac.id, age_category_id=age.id, name="H")
    a = Tla3bnyTeam(academy_id=ac.id, age_category_id=age.id, name="A")
    comp = Tla3bnyCompetition(name="League", season_id=season.id, status="active")
    db.session.add_all([h, a, comp])
    db.session.flush()
    hk = Tla3bnyPlayer(name="HomeKeeper", dob=date(2012, 1, 1), position="GK")
    ak = Tla3bnyPlayer(name="AwayKeeper", dob=date(2012, 1, 1), position="GK")
    benched = Tla3bnyPlayer(name="BenchKeeper", dob=date(2012, 1, 1), position="GK")
    db.session.add_all([hk, ak, benched])
    db.session.flush()

    def match(hs, as_, het=None, aet=None, status="finished"):
        m = Tla3bnyMatch(competition_id=comp.id, age_category_id=age.id,
                         home_team_id=h.id, away_team_id=a.id, status=status,
                         home_score=hs, away_score=as_, home_score_et=het, away_score_et=aet)
        db.session.add(m)
        db.session.flush()
        for team, keeper in ((h, hk), (a, ak)):
            lu = Tla3bnyLineup(match_id=m.id, team_id=team.id)
            db.session.add(lu)
            db.session.flush()
            db.session.add(Tla3bnyLineupSlot(lineup_id=lu.id, player_id=keeper.id,
                                             position_slot="GK", is_substitute=False))
            if team is h:
                # A keeper on the bench gets nothing.
                db.session.add(Tla3bnyLineupSlot(lineup_id=lu.id, player_id=benched.id,
                                                 position_slot=None, is_substitute=True))
        return m

    match(2, 0)               # home keeper: clean sheet
    match(0, 0)               # both keepers
    match(1, 1)               # nobody
    match(0, 0, het=0, aet=1)  # level after 90, home conceded in extra time: away only
    match(0, 0, status="scheduled")  # not played: nothing
    db.session.commit()
    return comp.id, age.id, hk.id, ak.id, benched.id


def test_substitute_keeper_is_credited_too(client):
    app, db = client
    c = app.test_client()
    comp_id, age_id, hk, ak, benched = _seed(db)
    from app.models import Tla3bnyMatch, Tla3bnyMatchEvent, Tla3bnyPlayer

    # In the 2-0 match the home keeper goes off at 60' for the bench keeper,
    # while an outfield swap happens in the same minute (recorded first).
    m = Tla3bnyMatch.query.filter_by(home_score=2, away_score=0).one()
    outfield_in = Tla3bnyPlayer(name="OutfieldIn")
    outfield_out = Tla3bnyPlayer(name="OutfieldOut")
    db.session.add_all([outfield_in, outfield_out])
    db.session.flush()
    for etype, pid in (("substitution_out", outfield_out.id), ("substitution_in", outfield_in.id),
                       ("substitution_out", hk), ("substitution_in", benched)):
        db.session.add(Tla3bnyMatchEvent(match_id=m.id, team_id=m.home_team_id,
                                         player_id=pid, event_type=etype, minute=60))
    db.session.commit()

    r = c.get(f"/api/tla3bny/analysis?competition_id={comp_id}&age_category_id={age_id}&fresh=1")
    board = {row["player_name"]: row["count"] for row in r.get_json()["clean_sheets"]}
    # Both keepers of that match are credited; the outfield sub isn't.
    assert board == {"HomeKeeper": 2, "AwayKeeper": 2, "BenchKeeper": 1}
    s = c.get(f"/api/tla3bny/players/{benched}/stats").get_json()
    assert s["totals"]["clean_sheets"] == 1


def test_clean_sheets_board_and_keeper_stats(client):
    app, db = client
    c = app.test_client()
    comp_id, age_id, hk, ak, benched = _seed(db)

    r = c.get(f"/api/tla3bny/analysis?competition_id={comp_id}&age_category_id={age_id}&fresh=1")
    board = {row["player_name"]: row["count"] for row in r.get_json()["clean_sheets"]}
    assert board == {"HomeKeeper": 2, "AwayKeeper": 2}
    row = r.get_json()["clean_sheets"][0]
    assert row["team_name"] and row["player_id"] in (hk, ak)

    s = c.get(f"/api/tla3bny/players/{hk}/stats").get_json()
    assert s["totals"]["clean_sheets"] == 2
    assert s["by_competition"][0]["clean_sheets"] == 2
    assert c.get(f"/api/tla3bny/players/{benched}/stats").get_json()["totals"]["clean_sheets"] == 0
