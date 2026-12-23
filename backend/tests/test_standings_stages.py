"""Which stages count in which table (services.tables)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_bulk_match_placement import _setup  # noqa: E402

from app.extensions import db  # noqa: E402


class _Comp:
    """A competition with four teams and whatever stages a test asks for."""

    def __init__(self):
        from app.models import Competition, CompetitionTeam, Match, Stage, Team, Club

        self.app, ctx, _ = _setup()
        self.cx = self.app.app_context()
        self.cx.push()
        old = db.session.get(Competition, db.session.get(Stage, ctx["stage1_id"]).competition_id)
        Match.query.delete()
        comp = Competition(season_id=old.season_id, age_group_id=old.age_group_id,
                           code="t", name_ar="ت")
        db.session.add(comp)
        db.session.flush()
        self.cid, self.teams, self.order = comp.id, [], 0
        for i in range(4):
            club = Club(name_ar=f"n{i}", name_en=f"n{i}")
            db.session.add(club)
            db.session.flush()
            team = Team(club_id=club.id, age_group_id=old.age_group_id)
            db.session.add(team)
            db.session.flush()
            db.session.add(CompetitionTeam(competition_id=comp.id, team_id=team.id))
            self.teams.append(team.id)

    def stage(self, carries=True, type="league", name=None):
        from app.models import Stage
        self.order += 1
        s = Stage(competition_id=self.cid, stage_order=self.order, type=type,
                  carries_points=carries, name_ar=name)
        db.session.add(s)
        db.session.flush()
        return s.id

    def group(self, stage, name, *teams):
        from app.models import Group, GroupTeam
        g = Group(stage_id=stage, name_ar=name)
        db.session.add(g)
        db.session.flush()
        for t in teams:
            db.session.add(GroupTeam(group_id=g.id, team_id=self.teams[t]))
        return g.id

    def play(self, stage, h, a, group=None, label=None):
        from app.models import Match
        db.session.add(Match(
            stage_id=stage, group_id=group, home_team_id=self.teams[h],
            away_team_id=self.teams[a], home_score=1, away_score=0,
            status="completed", round_label_ar=label))

    def tables(self):
        from app.services.tables import standings_by_group
        db.session.commit()
        return {
            (b["group"].name_ar if b["group"] else None):
                {self.teams.index(s.team_id): s.played for s in b["standings"]}
            for b in standings_by_group(self.cid)
        }


@pytest.fixture()
def c():
    comp = _Comp()
    yield comp
    db.session.remove()
    comp.cx.pop()


def test_first_stage_table_stops_at_its_own_stage(c):
    s1, s2 = c.stage(), c.stage()
    a, top = c.group(s1, "A", 0, 1), c.group(s2, "Top", 0, 1)
    c.play(s1, 0, 1, a)
    c.play(s2, 0, 1, top)
    assert c.tables() == {"A": {0: 1, 1: 1}, "Top": {0: 2, 1: 2},
                          None: {2: 0, 3: 0}}


def test_second_stage_can_start_from_zero(c):
    s1, s2 = c.stage(), c.stage(carries=False)
    a, top = c.group(s1, "A", 0, 1), c.group(s2, "Top", 0, 1)
    c.play(s1, 0, 1, a)
    c.play(s2, 0, 1, top)
    t = c.tables()
    assert (t["A"], t["Top"]) == ({0: 1, 1: 1}, {0: 1, 1: 1})


def test_carrying_goes_back_to_the_last_restart_only(c):
    s1, s2, s3 = c.stage(), c.stage(carries=False), c.stage()
    for s, name in ((s1, "A"), (s2, "B"), (s3, "C")):
        c.play(s, 0, 1, c.group(s, name, 0, 1))
    t = c.tables()
    assert [t[n][0] for n in "ABC"] == [1, 1, 2]


def test_qualifiers_mutual_matches_count_in_both_tables(c):
    """Moved to the second stage, but still labelled with the first stage's group."""
    s1, s2 = c.stage(), c.stage(carries=False)
    a, top = c.group(s1, "2A", 0, 1, 2), c.group(s2, "Top", 0, 1, 3)
    c.play(s1, 0, 2, a, "2A")
    c.play(s2, 0, 1, None, "2A")   # played in 2A, carried to the second stage
    c.play(s2, 0, 3, top, "Top")
    t = c.tables()
    assert t["2A"] == {0: 2, 1: 1, 2: 1}
    assert t["Top"] == {0: 2, 1: 1, 3: 1}


def test_a_same_named_group_in_the_later_stage_keeps_its_matches(c):
    s1, s2 = c.stage(), c.stage()
    c.group(s1, "1", 0, 1)
    c.group(s2, "1", 0, 1)
    c.play(s2, 0, 1, None, "1")
    from app.services.tables import standings_by_group
    db.session.commit()
    played = [b["standings"][0].played for b in standings_by_group(c.cid) if b["group"]]
    assert sorted(played) == [0, 1]


def test_a_later_stage_without_groups_still_counts(c):
    """Nothing else would show those results."""
    s1, s2 = c.stage(), c.stage()
    a = c.group(s1, "A", 0, 1)
    c.play(s1, 0, 1, a)
    c.play(s2, 0, 1)
    assert c.tables()["A"] == {0: 2, 1: 2}


def test_split_groups_carry_the_groupless_first_stage(c):
    s1, s2, s3 = c.stage(), c.stage(), c.stage()
    top, rest = c.group(s2, "Top", 0, 1), c.group(s3, "Rest", 2, 3)
    c.play(s1, 0, 2)
    c.play(s1, 1, 3)
    c.play(s2, 0, 1, top)
    c.play(s3, 2, 3, rest)
    assert c.tables() == {"Top": {0: 2, 1: 2}, "Rest": {2: 2, 3: 2}}


def test_no_groups_one_table_when_points_carry(c):
    s1, s2, ko = c.stage(), c.stage(), c.stage(type="knockout", carries=False)
    c.play(s1, 0, 1)
    c.play(s2, 0, 1)
    c.play(ko, 0, 1)
    assert c.tables() == {None: {0: 2, 1: 2, 2: 0, 3: 0}}


def test_no_groups_restart_gives_each_run_its_table(c):
    s1, s2 = c.stage(name="Phase 1"), c.stage(carries=False)
    c.play(s1, 0, 1)
    c.play(s1, 2, 3)
    # Not split until the new stage has matches.
    assert c.tables() == {None: {0: 1, 1: 1, 2: 1, 3: 1}}
    c.play(s2, 0, 1)
    assert c.tables() == {"Phase 1": {0: 1, 1: 1, 2: 1, 3: 1},
                          "المرحلة 2": {0: 1, 1: 1}}


def _blocks(c):
    from app.api.serializers import _standings_blocks
    db.session.commit()
    return _standings_blocks(c.cid)


def test_same_named_groups_of_two_stages_stay_apart_and_in_stage_order(c):
    # Stage 1 has groups 1 and 2; stage 2 restarts with its own «1». Both «1»
    # tables are served, told apart by their stage, stage 1's groups first —
    # even though stage 2's «1» has the lower sort_order of the two «2»s.
    s1, s2 = c.stage(carries=False, name="الأولى"), c.stage(carries=False, name="الثانية")
    g1, g2 = c.group(s1, "1", 0, 1), c.group(s1, "2", 2, 3)
    top = c.group(s2, "1", 0, 2)
    from app.models import Group
    for gid, order in ((g1, 0), (g2, 1), (top, 0)):  # as the admin numbers them
        db.session.get(Group, gid).sort_order = order
    c.play(s1, 0, 1, g1)
    c.play(s1, 2, 3, g2)
    c.play(s2, 0, 2, top)
    got = [(b["group"]["ar"], b["stage"]["id"], len(b["rows"])) for b in _blocks(c)]
    assert got == [("1", str(s1), 2), ("2", str(s1), 2), ("1", str(s2), 2)]


def test_single_stage_groups_unchanged_apart_from_the_stage_tag(c):
    s1 = c.stage()
    c.group(s1, "B", 0, 1)
    c.group(s1, "A", 2, 3)
    blocks = _blocks(c)
    assert [b["group"]["ar"] for b in blocks] == ["B", "A"]  # admin order kept
    assert {b["stage"]["id"] for b in blocks} == {str(s1)}


def test_league_without_groups_has_no_stage_tag(c):
    s1, s2 = c.stage(), c.stage(carries=False, name="الثانية")
    c.play(s1, 0, 1)
    c.play(s2, 2, 3)
    assert all(b["stage"] is None for b in _blocks(c))


def test_feed_tells_each_match_and_team_group_its_stage(c):
    # The Matches/Teams/Stats stage tabs need each match's stage and each team's
    # group per stage, since the group names repeat across stages.
    from app.api.serializers import competition_data
    s1, s2 = c.stage(carries=False, name="الأولى"), c.stage(carries=False, name="الثانية")
    c.group(s1, "1", 0, 1)
    c.group(s2, "1", 0, 2)
    c.play(s1, 0, 1)
    c.play(s2, 0, 2)
    db.session.commit()
    d = competition_data(c.cid)
    assert [(s["id"], s["name"]["ar"], s["order"]) for s in d["stages"]] == [
        (str(s1), "الأولى", 1), (str(s2), "الثانية", 2)]
    assert sorted(m["stage_id"] for m in d["matches"]) == sorted([str(s1), str(s2)])
    team0 = next(t for t in d["teams"] if t["team_id"] == str(c.teams[0]))
    assert [(g["stage_id"], g["group"]["ar"]) for g in team0["stage_groups"]] == [
        (str(s1), "1"), (str(s2), "1")]


def test_home_feed_names_the_stage_only_when_several_are_played(c):
    # Each stage numbers its rounds and groups afresh, so the home feed must say
    # which stage a card is in, but only once two stages have fixtures.
    from app.api.serializers import all_matches
    s1, s2 = c.stage(carries=False, name="الأولى"), c.stage(carries=False, name="الثانية")
    c.play(s1, 0, 1)
    db.session.commit()
    assert [m["stage_name"] for m in all_matches("")["matches"]] == [None]
    c.play(s2, 0, 2)
    db.session.commit()
    assert sorted(m["stage_name"]["ar"] for m in all_matches("")["matches"]) == [
        "الأولى", "الثانية"]
