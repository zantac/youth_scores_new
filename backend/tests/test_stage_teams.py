"""A league or knockout stage without groups can name its teams (StageTeam).

A league stage with a list gets its own table, which follows the stage's
carries_points exactly like a group of that stage would: carry = the teams
keep their earlier points and goals; from zero = only this stage's matches.
With no list anywhere, the standings are exactly as before."""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_standings_stages import _Comp, _blocks, c  # noqa: E402,F401

from app.extensions import db  # noqa: E402


def _list(c, stage, *teams):
    from app.models import StageTeam
    for t in teams:
        db.session.add(StageTeam(stage_id=stage, team_id=c.teams[t]))


# ── no groups anywhere ───────────────────────────────────────────────────────

def test_listed_stage_carrying_points_keeps_earlier_points_and_goals(c):
    s1, s2 = c.stage(name="الأولى"), c.stage(name="السداسي")
    _list(c, s2, 0, 1)
    c.play(s1, 0, 2)
    c.play(s1, 1, 3)
    c.play(s2, 0, 1)
    t = c.tables()
    # Stage 1 keeps its full table; stage 2's table holds just its two teams,
    # with their stage-1 match counted too.
    assert t["الأولى"] == {0: 1, 1: 1, 2: 1, 3: 1}
    assert t["السداسي"] == {0: 2, 1: 2}


def test_listed_stage_from_zero_counts_only_its_own_matches(c):
    s1, s2 = c.stage(name="الأولى"), c.stage(carries=False, name="السداسي")
    _list(c, s2, 0, 1)
    c.play(s1, 0, 2)
    c.play(s2, 0, 1)
    assert c.tables()["السداسي"] == {0: 1, 1: 1}


def test_listed_stage_shows_its_teams_before_kick_off_and_is_filed_under_it(c):
    s1, s2 = c.stage(name="الأولى"), c.stage(name="السداسي")
    _list(c, s2, 0, 1)
    c.play(s1, 0, 2)
    blocks = {b["group"]["ar"]: b for b in _blocks(c)}
    assert {r["team_id"] for r in blocks["السداسي"]["rows"]} == {str(c.teams[0]), str(c.teams[1])}
    assert blocks["السداسي"]["stage"]["id"] == str(s2)
    assert blocks["الأولى"]["stage"]["id"] == str(s1)


def test_a_carrying_stage_after_a_listed_one_joins_its_table(c):
    s1, s2, s3 = c.stage(name="1"), c.stage(name="2"), c.stage(name="3")
    _list(c, s2, 0, 1)
    c.play(s1, 0, 2)
    c.play(s2, 0, 1)
    c.play(s3, 0, 1)
    # Team 0: its stage-1 match carried in, plus stages 2 and 3. Team 1: 2 and 3.
    assert c.tables()["2"] == {0: 3, 1: 2}


def test_carry_goes_back_to_the_last_restart_only(c):
    s1, s2, s3 = c.stage(name="1"), c.stage(carries=False, name="2"), c.stage(name="3")
    _list(c, s3, 0, 1)
    c.play(s1, 0, 1)     # before the restart: not carried into stage 3
    c.play(s2, 0, 1)
    c.play(s3, 0, 1)
    assert c.tables()["3"] == {0: 2, 1: 2}


def test_a_knockout_list_makes_no_table(c):
    s1, ko = c.stage(), c.stage(type="knockout", carries=False)
    _list(c, ko, 0, 1)
    c.play(s1, 0, 1)
    c.play(ko, 0, 1)
    # Exactly as without the list: one table for the league.
    assert c.tables() == {None: {0: 1, 1: 1, 2: 0, 3: 0}}


# ── with groups ──────────────────────────────────────────────────────────────

def test_listed_stage_after_groups_is_one_more_table(c):
    s1, s2 = c.stage(), c.stage(name="النهائي")
    a, b = c.group(s1, "A", 0, 1), c.group(s1, "B", 2, 3)
    _list(c, s2, 0, 2)
    c.play(s1, 0, 1, a)
    c.play(s1, 2, 3, b)
    c.play(s2, 0, 2)
    t = c.tables()
    # Stage 2's match stays out of the group tables (it has its own now)...
    assert t["A"] == {0: 1, 1: 1} and t["B"] == {2: 1, 3: 1}
    # ...and its table carries the qualifiers' group results.
    assert t["النهائي"] == {0: 2, 2: 2}


def test_listed_stage_after_groups_from_zero(c):
    s1, s2 = c.stage(), c.stage(carries=False, name="النهائي")
    a = c.group(s1, "A", 0, 1)
    _list(c, s2, 0, 1)
    c.play(s1, 0, 1, a)
    c.play(s2, 0, 1)
    assert c.tables()["النهائي"] == {0: 1, 1: 1}


def test_groups_win_over_a_list_on_the_same_stage(c):
    s1 = c.stage()
    c.group(s1, "A", 0, 1)
    _list(c, s1, 2, 3)
    assert set(c.tables()) == {"A", None}


# ── admin endpoints and match creation ───────────────────────────────────────

def _client(c):
    from app.models import AdminUser
    from app.services import auth
    u = AdminUser.query.filter_by(username="e").one()
    return c.app.test_client(), {"Authorization": f"Bearer {auth.generate_token(u)}"}


def test_admin_stage_team_endpoints(c):
    s1, ko = c.stage(), c.stage(type="knockout")
    grp = c.stage(type="group")
    db.session.commit()
    cl, h = _client(c)

    r = cl.post(f"/api/admin/stages/{ko}/teams", json={"team_ids": [c.teams[0], c.teams[1], 999999]}, headers=h)
    assert r.status_code == 201 and sorted(r.get_json()["added"]) == sorted(c.teams[:2])
    listed = cl.get(f"/api/admin/stages/{ko}/teams", headers=h).get_json()["teams"]
    assert {t["id"] for t in listed} == set(c.teams[:2])

    # A group stage splits its teams into groups instead.
    assert cl.post(f"/api/admin/stages/{grp}/teams", json={"team_ids": [c.teams[0]]}, headers=h).status_code == 400
    # A stage with a list can't also get groups.
    assert cl.post(f"/api/admin/stages/{ko}/groups", json={"name_ar": "x"}, headers=h).status_code == 409

    # A match in that stage must be between two of its teams.
    body = {"home_team_id": c.teams[0], "away_team_id": c.teams[2], "stage_id": ko}
    assert cl.post(f"/api/admin/competitions/{c.cid}/matches", json=body, headers=h).status_code == 400
    body["away_team_id"] = c.teams[1]
    assert cl.post(f"/api/admin/competitions/{c.cid}/matches", json=body, headers=h).status_code == 201

    assert cl.delete(f"/api/admin/stages/{ko}/teams/{c.teams[1]}", headers=h).status_code == 200
    assert {t["id"] for t in cl.get(f"/api/admin/stages/{ko}/teams", headers=h).get_json()["teams"]} == {c.teams[0]}
