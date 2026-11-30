"""Move dates, duplicates, deletes and partial edits in the admin API."""

import os
import sys
from datetime import date, datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_bulk_match_placement import _setup  # noqa: E402

from app.extensions import db  # noqa: E402

TODAY = date(2026, 11, 30)


class _Site:
    def __init__(self):
        self.app, self.ctx, self.hdr = _setup()
        self.c = self.app.test_client()
        with self.app.app_context():
            from app.models import AgeGroup, Competition, Player, PlayerTeam, Season, Stage, Team
            comp = db.session.get(Competition, db.session.get(Stage, self.ctx["stage1_id"]).competition_id)
            self.comp, self.season, self.age = comp.id, comp.season_id, comp.age_group_id
            season = db.session.get(Season, self.season)
            season.start_date, season.end_date, season.is_active = date(2026, 8, 1), date(2027, 6, 30), True
            home = db.session.get(Team, self.ctx["home_id"])
            older = AgeGroup(name_ar="تحت 19", name_en="U19", oldest_birth_year=2007)
            db.session.add(older)
            db.session.flush()
            same_club = Team(club_id=home.club_id, age_group_id=older.id)
            p = Player(full_name_ar="لاعب", birth_year=2009)
            db.session.add_all([same_club, p])
            db.session.flush()
            pt = PlayerTeam(player_id=p.id, team_id=home.id, start_date=date(2026, 8, 1), status="active")
            db.session.add(pt)
            db.session.commit()
            self.player, self.reg, self.same_club = p.id, pt.id, same_club.id

    def call(self, method, path, **body):
        return getattr(self.c, method)(path, json=body, headers=self.hdr)

    def stints(self):
        with self.app.app_context():
            from app.models import PlayerTeam
            return {r.team_id: (r.start_date, r.end_date) for r in PlayerTeam.query.all()}


@pytest.fixture()
def s(monkeypatch):
    from app.api import manage
    monkeypatch.setattr(manage, "today_local", lambda: TODAY)
    return _Site()


SEASON_START = date(2026, 8, 1)
YESTERDAY = TODAY - timedelta(days=1)


def test_transfer_without_a_date_is_today(s):
    r = s.call("post", f"/api/admin/player-teams/{s.reg}/transfer", team_id=s.ctx["away_id"])
    assert r.status_code == 201
    assert s.stints() == {s.ctx["home_id"]: (SEASON_START, YESTERDAY),
                          s.ctx["away_id"]: (TODAY, None)}


def test_transfer_with_a_date_uses_it(s):
    s.call("post", f"/api/admin/player-teams/{s.reg}/transfer",
           team_id=s.ctx["away_id"], start_date="2026-10-01")
    assert s.stints()[s.ctx["away_id"]][0] == date(2026, 10, 1)


def attach(s, team):
    return s.call("post", f"/api/admin/teams/{team}/roster/attach", player_id=s.player)


def test_attaching_from_another_club_is_today(s):
    assert attach(s, s.ctx["away_id"]).status_code == 201
    assert s.stints() == {s.ctx["home_id"]: (SEASON_START, YESTERDAY),
                          s.ctx["away_id"]: (TODAY, None)}


def test_attaching_within_the_club_still_starts_with_the_season(s):
    attach(s, s.same_club)
    assert s.stints() == {s.ctx["home_id"]: (SEASON_START, None),
                          s.same_club: (SEASON_START, None)}


@pytest.mark.parametrize("ended,start", [
    (date(2026, 10, 1), TODAY),          # left another club this season
    (date(2026, 5, 1), SEASON_START),    # left before it
])
def test_attaching_after_an_ended_spell(s, ended, start):
    with s.app.app_context():
        from app.models import PlayerTeam
        pt = db.session.get(PlayerTeam, s.reg)
        pt.start_date, pt.end_date = date(2025, 8, 1), ended
        db.session.commit()
    attach(s, s.ctx["away_id"])
    assert s.stints()[s.ctx["away_id"]] == (start, None)


def test_duplicate_competition_gets_a_message(s):
    body = dict(season_id=s.season, code="dup", age_group_id=s.age, name_ar="x")
    a = s.call("post", "/api/admin/competitions-manage", **body)
    b = s.call("post", "/api/admin/competitions-manage", **body)
    assert (a.status_code, b.status_code) == (201, 409) and "بطولة" in b.get_json()["error"]
    other = s.call("post", "/api/admin/competitions-manage", **{**body, "sector_ar": "قطاع"})
    oid = other.get_json()["competition"]["id"]
    r = s.call("patch", f"/api/admin/competitions-manage/{oid}", sector_ar="")
    assert r.status_code == 409


def test_competition_without_a_sector_stays_in_the_feed(s):
    body = dict(season_id=s.season, code="mix", age_group_id=s.age, name_ar="كأس")
    plain = s.call("post", "/api/admin/competitions-manage", **body).get_json()["competition"]["id"]
    sector = s.call("post", "/api/admin/competitions-manage",
                    **{**body, "sector_ar": "القاهرة"}).get_json()["competition"]["id"]
    feed = s.c.get("/api/data").get_json()
    comp = next(c for x in feed["seasons"] for c in x["competitions"] if c["competition_id"] == "mix")
    age = comp["ages"][0]
    assert age["sector"]["ar"] == ["كأس", "القاهرة"]
    assert [u.split("/")[-2] for u in age["matchesurl"]] == [str(plain), str(sector)]


def test_season_cannot_end_before_it_starts(s):
    r = s.call("patch", f"/api/admin/seasons/{s.season}", end_date="2020-01-01")
    assert r.status_code == 400


def test_unhandled_db_error_is_a_message(s):
    r = s.call("patch", f"/api/admin/seasons/{s.season}", name_ar={"not": "text"})
    assert r.status_code == 500 and r.get_json()["error"]
    assert s.call("patch", f"/api/admin/seasons/{s.season}", name_ar="ok").status_code == 200


@pytest.mark.parametrize("age_hours,status", [(48, 200), (2, 409)])
def test_stage_with_only_deleted_matches(s, age_hours, status):
    with s.app.app_context():
        from app.models import Match
        db.session.get(Match, s.ctx["match_id"]).deleted_at = (
            datetime.utcnow() - timedelta(hours=age_hours))
        db.session.commit()
    assert s.call("delete", f"/api/admin/stages/{s.ctx['stage1_id']}").status_code == status


def test_stage_with_a_live_match_is_kept(s):
    assert s.call("delete", f"/api/admin/stages/{s.ctx['stage1_id']}").status_code == 409


def test_one_group_per_stage(s):
    def group(stage, name):
        return s.call("post", f"/api/admin/stages/{stage}/groups", name_ar=name).get_json()["group"]["id"]

    a, b = group(s.ctx["stage1_id"], "A"), group(s.ctx["stage1_id"], "B")
    later = group(s.ctx["stage2_id"], "C")
    home, away = s.ctx["home_id"], s.ctx["away_id"]

    def add(g, **body):
        return s.call("post", f"/api/admin/groups/{g}/teams", **body)

    assert add(a, team_id=home).status_code == 201
    r = add(b, team_id=home)
    assert r.status_code == 409 and "A" in r.get_json()["error"]
    added = add(b, team_ids=[home, away, away]).get_json()["teams"]
    assert len(added) == 1  # home is already in A
    assert add(later, team_id=home).status_code == 201


def match(s, **body):
    return s.call("patch", f"/api/admin/matches/{s.ctx['match_id']}", **body)


def test_partial_goal_and_card_edits_keep_the_rest(s):
    url = f"/api/admin/matches/{s.ctx['match_id']}"
    home, away = s.ctx["home_id"], s.ctx["away_id"]
    g = s.call("post", url + "/goals", team_id=home, scorer="س", assist="ص",
               minute=10, is_penalty=True).get_json()["goals"][0]

    def edit(**body):
        return s.call("patch", f"/api/admin/goals/{g['id']}", **body)

    now = edit(minute=12).get_json()["goals"][0]
    assert {**now, "minute": 10} == g
    assert edit(assist=None).get_json()["goals"][0]["assist"] is None
    assert edit(team_id=away).status_code == 400  # the old scorer isn't in that team
    assert edit(scorer="ع").get_json()["goals"][0]["minute"] == 12

    c = s.call("post", url + "/cards", team_id=home, player="س", card_type="yellow",
               minute=5).get_json()["cards"][0]
    now = s.call("patch", f"/api/admin/cards/{c['id']}", card_type="red").get_json()["cards"][0]
    assert now == {**c, "card_type": "red"}


def test_a_finished_shootout_has_a_winner(s):
    done = dict(status="completed", home_score=1, away_score=1)
    assert match(s, **done, home_penalty_score=4, away_penalty_score=4).status_code == 400
    assert match(s).get_json()["status"] == "scheduled"  # nothing was saved
    assert match(s, status="live", home_score=1, away_score=1,
                 home_penalty_score=3, away_penalty_score=3).status_code == 200
    assert match(s, status="completed").status_code == 400
    assert match(s, status="completed", home_penalty_score=5, away_penalty_score=4).status_code == 200
    # A two-legged tie can go to penalties after a match with a winner.
    assert match(s, home_score=3, away_score=0).status_code == 200


def test_a_number_for_the_round_is_text(s):
    r = match(s, week=7, venue=5, note=None)
    assert r.status_code == 200
    assert (r.get_json()["week"], r.get_json()["venue"], r.get_json()["note"]) == ("7", "5", "")
