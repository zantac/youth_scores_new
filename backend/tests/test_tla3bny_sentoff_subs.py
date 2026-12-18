"""A player sent off (red, second yellow, or two yellows) can't be part of a
later substitution, in or out. Minute-aware: a sub before the card is fine."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_tla3bny_result_save import client, _match, _result, _seed  # noqa: E402,F401


def _ev(db, s, kind, minute, pid=None):
    return {"event_type": kind, "team_id": _match(db, s).home_team_id,
            "player_id": pid or s["approved_pid"], "minute": minute}


@pytest.mark.parametrize("cards", [
    [("red", 30)],
    [("second_yellow", 30)],
    [("yellow", 10), ("yellow", 30)],
])
def test_sub_after_a_sending_off_is_refused(client, cards):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    card_evs = [_ev(db, s, k, m) for k, m in cards]
    for kind in ("substitution_out", "substitution_in"):
        r = _result(c, s, {"events": [*card_evs, _ev(db, s, kind, 40)]})
        assert r.status_code == 400, kind
        assert "طرده" in r.get_json()["error"]
        # A sub with no minute can't be placed before the card either.
        r = _result(c, s, {"events": [*card_evs, _ev(db, s, kind, None)]})
        assert r.status_code == 400, kind


def test_sub_before_the_sending_off_is_allowed(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    r = _result(c, s, {"events": [
        _ev(db, s, "substitution_in", 20), _ev(db, s, "red", 70)]})
    assert r.status_code == 200


def test_one_yellow_does_not_bar_a_sub(client):
    app, db = client
    c = app.test_client()
    s = _seed(db)
    r = _result(c, s, {"events": [
        _ev(db, s, "yellow", 10), _ev(db, s, "substitution_out", 60)]})
    assert r.status_code == 200
