"""Match entry: results on undated matches, date/time validation, and restoring a
deleted match whose fixture has been re-created."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_bulk_match_placement import _match, _setup  # noqa: E402


@pytest.fixture()
def s():
    app, ctx, hdr = _setup()
    c = app.test_client()
    url = f"/api/admin/matches/{ctx['match_id']}"

    class S:
        pass

    s = S()
    s.ctx, s.client = ctx, c
    s.patch = lambda body: c.patch(url, json=body, headers=hdr)
    s.post = lambda path, body=None: c.post(path, json=body or {}, headers=hdr)
    s.delete = lambda: c.delete(url, headers=hdr)
    s.bulk = lambda body: c.patch(
        "/api/admin/matches/bulk",
        json={"match_ids": [ctx["match_id"]], **body}, headers=hdr)
    s.when = lambda: (lambda d: d and d.strftime("%Y-%m-%d %H:%M"))(
        _match(app, ctx["match_id"]).match_date)
    return s


def test_undated_match_accepts_a_result_sent_with_an_empty_date(s):
    assert s.patch({"date": ""}).status_code == 200
    r = s.patch({"date": "", "home_score": 2, "away_score": 1, "status": "completed"})
    assert r.status_code == 200
    assert (r.get_json()["home_score"], r.get_json()["away_score"]) == (2, 1)


def test_a_dated_result_still_cannot_lose_its_date(s):
    assert s.patch({"home_score": 1, "away_score": 0}).status_code == 200
    assert s.patch({"date": ""}).status_code == 400
    assert s.when() == "2026-03-01 15:00"


@pytest.mark.parametrize("body", [
    {"date": "2026-03-02", "time": "25:99"},
    {"date": "2026-13-40"},
    {"date": "nonsense", "time": "18:00"},
])
def test_bad_date_or_time_is_refused_and_changes_nothing(s, body):
    assert s.patch({**body, "venue": "X", "home_score": 5}).status_code == 400
    assert s.bulk({**body, "venue": "X"}).status_code == 400
    assert s.when() == "2026-03-01 15:00"
    m = s.client.get("/api/data").status_code  # the failed request left no mess
    assert m == 200
    r = s.patch({})
    assert r.get_json()["venue"] == "" and r.get_json()["home_score"] is None


def test_good_times_still_work(s):
    assert s.patch({"date": "2026-03-02", "time": "18:30"}).status_code == 200
    assert s.when() == "2026-03-02 18:30"
    assert s.patch({"date": "2026-03-03"}).status_code == 200  # keeps the time
    assert s.when() == "2026-03-03 18:30"
    assert s.patch({"date": "2026-03-03", "time": "19:00:00"}).status_code == 200
    assert s.when() == "2026-03-03 19:00"
    assert s.bulk({"time": "20:15"}).status_code == 200
    assert s.when() == "2026-03-03 20:15"
    assert s.bulk({"time": "8pm"}).status_code == 400


def test_restore_is_refused_once_the_fixture_was_recreated(s):
    assert s.delete().status_code == 200
    with s.client.application.app_context():
        from app.models import Match
        from app.extensions import db
        comp = db.session.get(Match, s.ctx["match_id"]).stage.competition_id
    body = {"home_team_id": s.ctx["home_id"], "away_team_id": s.ctx["away_id"],
            "stage_id": s.ctx["stage1_id"]}
    r = s.post(f"/api/admin/competitions/{comp}/matches", body)
    assert r.status_code == 201
    assert s.post(f"/api/admin/matches/{s.ctx['match_id']}/restore").status_code == 409


def test_restore_works_when_there_is_no_new_copy(s):
    assert s.delete().status_code == 200
    r = s.post(f"/api/admin/matches/{s.ctx['match_id']}/restore")
    assert r.status_code == 200 and r.get_json()["deleted_at"] is None
