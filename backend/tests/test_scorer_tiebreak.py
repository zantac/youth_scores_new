"""Top scorers level on goals: fewer matches first, then more goals + assists,
then by name. tla3bny ranks on the server; youthscores ranks in the clients
from the feed, so here we check the feed's `home_played` / `away_played`."""

import os
import tempfile
from datetime import date, datetime

import pytest

os.environ.setdefault("FLASK_ENV", "development")


@pytest.fixture()
def app():
    from app import create_app
    from app.config import DevelopmentConfig
    from app.extensions import db

    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    orig = DevelopmentConfig.SQLALCHEMY_DATABASE_URI
    DevelopmentConfig.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp.name}"
    try:
        app = create_app("development")
        with app.app_context():
            import app.models  # noqa: F401  register every table
            db.create_all()
            yield app
            db.session.remove()
            db.engine.dispose()
    finally:
        DevelopmentConfig.SQLALCHEMY_DATABASE_URI = orig
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def test_tla3bny_scorers_tiebreak(app):
    from app.extensions import db
    from app.models import (
        Tla3bnyAcademy, Tla3bnyAgeCategory, Tla3bnyCompetition, Tla3bnyLineup,
        Tla3bnyLineupSlot, Tla3bnyMatch, Tla3bnyMatchEvent, Tla3bnyPlayer,
        Tla3bnySeason, Tla3bnyTeam,
    )
    from app.api.tla3bny.matches import _compute_analysis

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

    # All four score 2. Slow played 3 matches; the rest 2. Of those, Bravo
    # also has an assist; Alpha and Charlie are level on everything.
    names = ["Slow", "Charlie", "Alpha", "Bravo"]
    ps = {n: Tla3bnyPlayer(name=n) for n in names}
    db.session.add_all(ps.values())
    db.session.flush()

    matches = []
    for _ in range(3):
        m = Tla3bnyMatch(competition_id=comp.id, age_category_id=age.id,
                         home_team_id=h.id, away_team_id=a.id, status="finished")
        db.session.add(m)
        matches.append(m)
    db.session.flush()

    def ev(m, n, t):
        db.session.add(Tla3bnyMatchEvent(match_id=m.id, player_id=ps[n].id,
                                         team_id=h.id, event_type=t, is_own_goal=False))

    for n in names:
        ev(matches[0], n, "goal")
        ev(matches[1], n, "goal")
    ev(matches[1], "Bravo", "assist")
    # Slow's third match comes from a lineup slot alone, without an event.
    lu = Tla3bnyLineup(match_id=matches[2].id, team_id=h.id)
    db.session.add(lu)
    db.session.flush()
    db.session.add(Tla3bnyLineupSlot(lineup_id=lu.id, player_id=ps["Slow"].id))
    db.session.commit()

    board = _compute_analysis(comp.id, age.id, None)["top_scorers"]
    assert [r["player_name"] for r in board] == ["Bravo", "Alpha", "Charlie", "Slow"]


def test_youthscores_feed_lists_who_played(app):
    from app.extensions import db
    from app.models import (
        AgeGroup, Club, Team, Season, Competition, Stage, CompetitionTeam,
        Match, MatchGoal, MatchCard, MatchPlayer, Player,
    )
    from app.api import serializers

    ag = AgeGroup(name_ar="تحت 17", name_en="U17", oldest_birth_year=2009)
    hc, ac = Club(name_ar="هوم", name_en="Home"), Club(name_ar="أواي", name_en="Away")
    db.session.add_all([ag, hc, ac])
    db.session.flush()
    home, away = Team(club_id=hc.id, age_group_id=ag.id), Team(club_id=ac.id, age_group_id=ag.id)
    season = Season(name_ar="2026", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
    db.session.add_all([home, away, season])
    db.session.flush()
    comp = Competition(season_id=season.id, age_group_id=ag.id, name_ar="الدوري")
    db.session.add(comp)
    db.session.flush()
    stage = Stage(competition_id=comp.id, stage_order=1, type="league")
    db.session.add_all([stage,
                        CompetitionTeam(competition_id=comp.id, team_id=home.id),
                        CompetitionTeam(competition_id=comp.id, team_id=away.id)])
    db.session.flush()
    m = Match(stage_id=stage.id, home_team_id=home.id, away_team_id=away.id,
              status="completed", home_score=2, away_score=0,
              match_date=datetime(2026, 3, 1, 15, 0))
    db.session.add(m)
    names = ["هداف", "صانع", "أساسي", "مستدعى", "منذر", "عكسي"]
    p = {n: Player(full_name_ar=n, birth_year=2009) for n in names}
    db.session.add_all(p.values())
    db.session.flush()
    db.session.add_all([
        MatchGoal(match_id=m.id, team_id=home.id, scorer_id=p["هداف"].id,
                  assist_id=p["صانع"].id, is_own_goal=False),
        # An away player's own goal, filed under the home side it helped.
        MatchGoal(match_id=m.id, team_id=home.id, scorer_id=p["عكسي"].id,
                  is_own_goal=True),
        MatchPlayer(match_id=m.id, team_id=home.id, player_id=p["أساسي"].id,
                    role="start", is_starter=True),
        # Only called up: he did not play.
        MatchPlayer(match_id=m.id, team_id=home.id, player_id=p["مستدعى"].id,
                    role="called", is_starter=False),
        MatchCard(match_id=m.id, team_id=away.id, player_id=p["منذر"].id,
                  card_type="yellow"),
    ])
    db.session.commit()

    row = serializers.competition_data(comp.id)["matches"][0]
    assert set(row["home_played"]) == {"هداف", "صانع", "أساسي"}
    assert set(row["away_played"]) == {"منذر", "عكسي"}
