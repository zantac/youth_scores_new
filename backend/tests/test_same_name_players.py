"""Entering a match for a team with two players of the same name."""

import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_bulk_match_placement import _setup  # noqa: E402

from app.extensions import db  # noqa: E402


class _Site:
    def __init__(self):
        self.app, self.ctx, self.hdr = _setup()
        self.c = self.app.test_client()
        self.url = f"/api/admin/matches/{self.ctx['match_id']}"
        home, away = self.ctx["home_id"], self.ctx["away_id"]
        self.a = self.add("أحمد محمد", home, 10, 2009)
        self.b = self.add("احمد محمد", home, None, 2010)  # same name, other spelling
        self.solo = self.add("علي", home, 7, 2009)
        self.other = self.add("أحمد محمد", away, 9, 2009)  # another team: no clash
        self.la = f"أحمد محمد (#10 · 2009) [{self.a}]"
        self.lb = f"احمد محمد (2010) [{self.b}]"

    def add(self, name, team, shirt, year):
        from app.models import Player, PlayerTeam
        with self.app.app_context():
            p = Player(full_name_ar=name, birth_year=year)
            db.session.add(p)
            db.session.flush()
            db.session.add(PlayerTeam(player_id=p.id, team_id=team, shirt_number=shirt,
                                      start_date=date(2026, 1, 1), status="active"))
            db.session.commit()
            return p.id

    def call(self, method, path, **body):
        return getattr(self.c, method)(path, json=body, headers=self.hdr)

    def goal(self, scorer, side="home_id", **kw):
        return self.call("post", self.url + "/goals", team_id=self.ctx[side], scorer=scorer, **kw)

    def lineup(self, **roles):
        return self.call("put", self.url + "/lineup", team_id=self.ctx["home_id"], **roles)

    def people(self):
        from app.models import Player
        with self.app.app_context():
            return Player.query.count()

    def scorers(self):
        from app.models import MatchGoal
        with self.app.app_context():
            return [g.scorer_id for g in MatchGoal.query.order_by(MatchGoal.id)]


@pytest.fixture()
def s():
    return _Site()


def names(s, team):
    r = s.c.get(f"/api/admin/teams/{s.ctx[team]}/players", headers=s.hdr)
    return {p["name"] for p in r.get_json()["players"]}


def test_only_players_sharing_a_name_are_labelled(s):
    assert names(s, "home_id") == {s.la, s.lb, "علي"}
    assert names(s, "away_id") == {"أحمد محمد"}


def test_the_chosen_player_gets_the_goal(s):
    assert s.goal(s.lb).status_code == 201
    r = s.goal(s.la, assist=s.lb)
    assert s.scorers() == [s.b, s.a]
    # Shown back the same way, so saving an edit keeps the player.
    g = r.get_json()["goals"][0]
    assert g["scorer"] in (s.la, s.lb)
    s.call("patch", f"/api/admin/goals/{g['id']}", **{**g, "minute": 5})
    assert s.scorers() == [s.b, s.a]


def test_a_bare_name_asks_which_player(s):
    before = s.people()
    r = s.goal("أحمد محمد")
    assert r.status_code == 409
    assert s.la in r.get_json()["error"] and s.lb in r.get_json()["error"]
    assert s.people() == before and s.scorers() == []


def test_names_that_are_not_shared_work_as_before(s):
    assert s.goal("علي").status_code == 201
    assert s.goal("أحمد محمد", side="away_id").status_code == 201
    assert s.scorers() == [s.solo, s.other]
    before = s.people()
    assert s.goal("لاعب جديد").status_code == 201  # quick add
    assert s.people() == before + 1


@pytest.mark.parametrize("bad", ["أحمد محمد (#10) [999999]", "اسم آخر [{solo}]", "أحمد محمد [{other}]"])
def test_a_stale_label_never_creates_a_player(s, bad):
    before = s.people()
    assert s.goal(bad.format(solo=s.solo, other=s.other)).status_code == 409
    assert s.people() == before


def test_a_label_survives_a_changed_shirt_number(s):
    from app.models import PlayerTeam
    with s.app.app_context():
        PlayerTeam.query.filter_by(player_id=s.a).update({"shirt_number": 11})
        db.session.commit()
    assert s.goal(s.la).status_code == 201
    assert s.scorers() == [s.a]


def test_both_fit_in_the_lineup_and_can_replace_each_other(s):
    r = s.lineup(starters=[s.la, "علي"], subs=[s.lb], called=[])
    side = r.get_json()["lineup"]["home"]
    assert (side["starters"], side["subs"]) == ([s.la, "علي"], [s.lb])
    # Sent back unchanged, it stays the same.
    again = s.lineup(starters=side["starters"], subs=side["subs"], called=[])
    assert again.get_json()["lineup"]["home"] == side
    r = s.call("post", s.url + "/subs", team_id=s.ctx["home_id"], player_out=s.la, player_in=s.lb)
    assert r.status_code == 201
    sub = r.get_json()["subs"][0]
    assert (sub["player_out"], sub["player_in"]) == (s.la, s.lb)


def test_own_goal_by_a_shared_name(s):
    r = s.goal(s.lb, side="away_id", is_own_goal=True)
    assert r.status_code == 201 and r.get_json()["goals"][0]["scorer"] == s.lb
    assert s.scorers() == [s.b]


def test_the_public_page_shows_plain_names(s):
    s.goal(s.la)
    s.lineup(starters=[s.la], subs=[s.lb], called=[])
    r = s.c.get(f"/api/matches/{s.ctx['match_id']}")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    news = s.c.get(s.url + f"/squad-news?team_id={s.ctx['home_id']}", headers=s.hdr).get_json()["body"]
    assert f"[{s.a}]" not in body and "#10" not in body
    assert f"[{s.a}]" not in news and "أحمد محمد" in news
