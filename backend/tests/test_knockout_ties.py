"""The knockout tree (services.knockout + api/knockout): drawing ties, working out
who went through, and moving a corrected winner on."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_bulk_match_placement import _setup  # noqa: E402

from app.extensions import db  # noqa: E402


class _Tree:
    """A competition with a fresh knockout stage and four more teams (t[0..3])."""

    def __init__(self):
        from app.models import Club, Competition, CompetitionTeam, Stage, Team
        self.app, ctx, self.hdr = _setup()
        self.c = self.app.test_client()
        with self.app.app_context():
            st = db.session.get(Stage, ctx["stage1_id"])
            comp = db.session.get(Competition, st.competition_id)
            ko = Stage(competition_id=comp.id, stage_order=3, type="knockout", name_ar="خروج")
            db.session.add(ko)
            self.t = []
            for i in range(4):
                club = Club(name_ar=f"نادي {i}", name_en=f"Club {i}")
                db.session.add(club)
                db.session.flush()
                team = Team(club_id=club.id, age_group_id=comp.age_group_id)
                db.session.add(team)
                db.session.flush()
                db.session.add(CompetitionTeam(competition_id=comp.id, team_id=team.id))
                self.t.append(team.id)
            db.session.commit()
            self.sid, self.cid = ko.id, comp.id

    def call(self, method, path, **body):
        r = getattr(self.c, method)(path, json=body, headers=self.hdr)
        return r, r.get_json()

    def tie(self, number, round_no, a=None, b=None, **kw):
        r, j = self.call("post", f"/api/admin/stages/{self.sid}/ties",
                         number=number, round_no=round_no, a=a or {}, b=b or {}, **kw)
        assert r.status_code == 201, j
        return next(t["id"] for t in j["ties"] if t["number"] == number)

    def matches(self, tie_id, home="a"):
        r, j = self.call("post", f"/api/admin/ties/{tie_id}/matches", home=home)
        assert r.status_code == 201, j
        return j["created"]

    def result(self, mid, h, a, hp=None, ap=None, expect=200):
        body = dict(status="completed", home_score=h, away_score=a)
        if hp is not None:
            body.update(home_penalty_score=hp, away_penalty_score=ap)
        r, j = self.call("patch", f"/api/admin/matches/{mid}", **body)
        assert r.status_code == expect, j
        return j

    def tree(self):
        from app.api.serializers import competition_data
        with self.app.app_context():
            return {t["number"]: t for t in competition_data(self.cid)["knockout"][0]["ties"]}

    def match(self, mid):
        from app.models import Match
        with self.app.app_context():
            m = db.session.get(Match, mid)
            return m.home_team_id, m.away_team_id


@pytest.fixture()
def k():
    return _Tree()


def _four(k):
    """Semi-finals 1 and 2, final 3, third place 4."""
    s1 = k.tie(1, 1, {"team_id": k.t[0]}, {"team_id": k.t[1]})
    s2 = k.tie(2, 1, {"team_id": k.t[2]}, {"team_id": k.t[3]}, slot=1)
    f = k.tie(3, 2, {"from_tie_id": s1}, {"from_tie_id": s2})
    third = k.tie(4, 2, {"from_tie_id": s1, "takes": "loser"},
                  {"from_tie_id": s2, "takes": "loser"}, is_third_place=True)
    return s1, s2, f, third


def test_round_names_count_back_from_the_final(k):
    from app.services.knockout import round_name
    assert round_name(5, 5)["ar"] == "النهائي"
    assert round_name(4, 5)["ar"] == "نصف النهائي"
    assert round_name(1, 5) == {"ar": "دور الـ32", "en": "Round of 32"}
    assert round_name(0, 5)["ar"] == "تحديد المركز الثالث"


def test_draw_rules(k):
    s1, s2, f, third = _four(k)
    # One numbering across the competition.
    r, j = k.call("post", f"/api/admin/stages/{k.sid}/ties", number=1, round_no=1)
    assert r.status_code == 400 and "مستخدم" in j["error"]
    # A team sits in one box only.
    r, j = k.call("post", f"/api/admin/stages/{k.sid}/ties", number=9, round_no=1,
                  a={"team_id": k.t[0]})
    assert r.status_code == 400
    # A winner goes to one place only.
    r, j = k.call("post", f"/api/admin/stages/{k.sid}/ties", number=9, round_no=3,
                  a={"from_tie_id": s1})
    assert r.status_code == 400
    # A side comes from an earlier round.
    r, j = k.call("patch", f"/api/admin/ties/{f}", round_no=1)
    assert r.status_code == 400
    tree = k.tree()
    assert tree[3]["a"] == {"from": 1, "takes": "winner", "team": None}
    assert tree[4]["b"] == {"from": 2, "takes": "loser", "team": None}


def test_winner_moves_on_and_names_the_next_match(k):
    s1, s2, f, third = _four(k)
    # No matches for a tie whose teams aren't known yet.
    r, _ = k.call("post", f"/api/admin/ties/{f}/matches")
    assert r.status_code == 400
    (m1,) = k.matches(s1, home="b")
    assert k.match(m1) == (k.t[1], k.t[0])  # the organiser chose b at home
    k.result(m1, 1, 2)                      # t1 1-2 t0 → t0 through
    (m2,) = k.matches(s2)
    k.result(m2, 1, 1, 3, 4)                # drawn, t3 wins on penalties
    tree = k.tree()
    assert tree[1]["winner"] == str(k.t[0])
    assert tree[1]["score"] == {"a": 2, "b": 1, "a_pens": None, "b_pens": None}
    assert tree[2]["winner"] == str(k.t[3])
    assert (tree[3]["a"]["team"], tree[3]["b"]["team"]) == (str(k.t[0]), str(k.t[3]))
    assert (tree[4]["a"]["team"], tree[4]["b"]["team"]) == (str(k.t[1]), str(k.t[2]))
    (mf,) = k.matches(f)
    assert k.match(mf) == (k.t[0], k.t[3])
    from app.models import Match
    with k.app.app_context():
        assert db.session.get(Match, mf).round_label_ar == "النهائي"


def test_two_legs_aggregate_then_penalties_no_away_goals(k):
    s1 = k.tie(1, 1, {"team_id": k.t[0]}, {"team_id": k.t[1]}, legs=2)
    m1, m2 = k.matches(s1)
    assert k.match(m1) == (k.t[0], k.t[1]) and k.match(m2) == (k.t[1], k.t[0])
    k.result(m1, 2, 1)
    assert k.tree()[1]["winner"] is None           # one leg isn't the tie
    k.result(m2, 1, 0)                             # 2-2 aggregate: away goals don't count
    assert k.tree()[1]["winner"] is None
    k.result(m2, 1, 0, 5, 4)                       # t1 wins the shoot-out
    t = k.tree()[1]
    assert t["winner"] == str(k.t[1])
    assert t["score"] == {"a": 2, "b": 2, "a_pens": 4, "b_pens": 5}
    from app.models import Match
    with k.app.app_context():
        assert db.session.get(Match, m1).round_label_ar == "النهائي - ذهاب"


def test_corrected_result_swaps_an_unplayed_next_match_but_not_a_played_one(k):
    s1, s2, f, third = _four(k)
    (m1,) = k.matches(s1)
    (m2,) = k.matches(s2)
    k.result(m1, 2, 0)                      # t0 through, t1 to third place
    k.result(m2, 0, 1)                      # t3 through, t2 to third place
    (mf,) = k.matches(f)
    (mt,) = k.matches(third)
    assert k.match(mf) == (k.t[0], k.t[3]) and k.match(mt) == (k.t[1], k.t[2])

    k.result(m1, 0, 2)                      # corrected: t1 won
    assert k.match(mf) == (k.t[1], k.t[3])  # the final gets t1 ...
    assert k.match(mt) == (k.t[0], k.t[2])  # ... and t0 plays for third

    # Clearing the result would leave the final with nobody: refused.
    r, j = k.call("patch", f"/api/admin/matches/{m1}", status="scheduled")
    assert r.status_code == 409

    k.result(mf, 1, 0)                      # the final is played
    j = k.result(m1, 3, 0, expect=409)      # now the semi can't change its winner
    assert "م 3" in j["error"]
    k.result(m1, 0, 3)                      # same winner, other score: fine
    assert k.match(mf) == (k.t[1], k.t[3])


def test_a_tie_match_keeps_its_teams_and_stage(k):
    s1, *_ = _four(k)
    (m1,) = k.matches(s1)
    r, _ = k.call("patch", f"/api/admin/matches/{m1}", home_team_id=k.t[2])
    assert r.status_code == 400
    r, _ = k.call("delete", f"/api/admin/ties/{s1}")
    assert r.status_code == 409


def test_round_names_typed_by_the_admin_reach_the_matches(k):
    s1, s2, f, third = _four(k)
    (m1,) = k.matches(s1)
    r, j = k.call("put", f"/api/admin/stages/{k.sid}/knockout/rounds",
                  rounds=[{"round_no": 1, "name_ar": "دور الأربعة", "name_en": "Last four"}])
    assert r.status_code == 200
    from app.models import Match
    with k.app.app_context():
        assert db.session.get(Match, m1).round_label_ar == "دور الأربعة"
    from app.api.serializers import competition_data
    with k.app.app_context():
        rounds = competition_data(k.cid)["knockout"][0]["rounds"]
    assert rounds[0] == {"round": 1, "name": {"ar": "دور الأربعة", "en": "Last four"}}
    assert rounds[-1]["name"]["ar"] == "تحديد المركز الثالث"
    # Clearing the name goes back to the automatic one.
    k.call("put", f"/api/admin/stages/{k.sid}/knockout/rounds", rounds=[{"round_no": 1}])
    with k.app.app_context():
        assert db.session.get(Match, m1).round_label_ar == "نصف النهائي"
