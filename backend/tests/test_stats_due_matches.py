"""Dashboard: a competition's missing results count only matches already due."""

import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(__file__))
from test_bulk_match_placement import _setup  # noqa: E402

from app.extensions import db  # noqa: E402
from app.services.local_time import today_local  # noqa: E402


def test_due_counts_only_matches_whose_day_has_come():
    app, ctx, hdr = _setup()
    from app.models import Match
    with app.app_context():
        today = datetime.combine(today_local(), datetime.min.time())
        # The setup's match (2026-03-01, scheduled) is removed so the counts
        # below don't depend on today's date.
        db.session.delete(db.session.get(Match, ctx["match_id"]))

        def add(status, when):
            db.session.add(Match(stage_id=ctx["stage1_id"], home_team_id=ctx["home_id"],
                                 away_team_id=ctx["away_id"], status=status, match_date=when))

        add("scheduled", today - timedelta(days=3))           # due
        add("live", today + timedelta(hours=23, minutes=30))   # due: later today
        add("completed", today - timedelta(days=1))            # played
        add("scheduled", today + timedelta(days=1))            # tomorrow: not yet
        add("scheduled", None)                                 # no date: not yet
        add("postponed", today - timedelta(days=2))            # no result to enter
        add("cancelled", today - timedelta(days=2))
        db.session.commit()

    body = app.test_client().get("/api/admin/stats", headers=hdr).get_json()
    comp = next(c for c in body["competitions"] if c["name"] == "الدوري")
    assert comp["total"] == 7
    assert comp["played"] == 1
    assert comp["due"] == 2
    other = next(c for c in body["competitions"] if c["name"] == "بطولة أخرى")
    assert other["due"] == 0
