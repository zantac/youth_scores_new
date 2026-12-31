import re
from collections import defaultdict
from datetime import datetime, timedelta

from flask import jsonify, request
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import joinedload, selectinload

from app.extensions import db
from app.models import (
    Tla3bnyAward,
    Tla3bnyCoach,
    Tla3bnyCompetition,
    Tla3bnyCompetitionAge,
    Tla3bnyCompetitionPlayer,
    Tla3bnyCompetitionTeam,
    Tla3bnyLineup,
    Tla3bnyLineupSlot,
    Tla3bnyMatch,
    Tla3bnyMatchEvent,
    Tla3bnyPlayer,
    Tla3bnyPlayerTeam,
    Tla3bnyPunishment,
    Tla3bnyStage,
    Tla3bnyTeam,
)
from app.models import codes
from app.services import cache
from app.services import notifications
from app.services import tla3bny_auth as auth
from app.services import tla3bny_reminders
from app.services import tla3bny_tables as tables

from . import tla3bny_bp
from .audit import _log
from ._helpers import (
    _ARABIC_DIGITS,
    _clamp_int,
    _clip,
    _err,
    _forbid,
    _fresh_requested,
    _int,
    _parse_date,
    _parse_date_or_error,
    _parse_time_or_error,
    _utcnow,
)

# Both status values used for "a result has been entered".
_FINISHED = codes.TLA3BNY_MATCH_DONE


@tla3bny_bp.get("/matches")
def list_matches():
    # Eager-load every relationship Tla3bnyMatch.to_dict() touches, so a list of
    # N matches costs a handful of queries instead of ~10 per match (N+1). The
    # collection (competition.ages, used by the `rules` property) is loaded with
    # selectinload to avoid multiplying the row count; the rest are 1:1 joins.
    q = Tla3bnyMatch.query.options(
        joinedload(Tla3bnyMatch.competition)
        .selectinload(Tla3bnyCompetition.ages)
        .joinedload(Tla3bnyCompetitionAge.age_category),
        joinedload(Tla3bnyMatch.age_category),
        joinedload(Tla3bnyMatch.competition_age).joinedload(
            Tla3bnyCompetitionAge.age_category
        ),
        joinedload(Tla3bnyMatch.stage),
        joinedload(Tla3bnyMatch.group),
        joinedload(Tla3bnyMatch.home_team).joinedload(Tla3bnyTeam.academy),
        joinedload(Tla3bnyMatch.home_team).joinedload(Tla3bnyTeam.age_category),
        joinedload(Tla3bnyMatch.away_team).joinedload(Tla3bnyTeam.academy),
        joinedload(Tla3bnyMatch.away_team).joinedload(Tla3bnyTeam.age_category),
        selectinload(Tla3bnyMatch.player_of_match_award).joinedload(Tla3bnyAward.player),
    )
    for field in ("competition_id", "age_category_id", "competition_age_id", "stage_id", "group_id"):
        val = request.args.get(field, type=int)
        if val:
            q = q.filter(getattr(Tla3bnyMatch, field) == val)
    status = request.args.get("status")
    if status:
        q = q.filter_by(status=status)
    team_id = request.args.get("team_id", type=int)
    if team_id:
        q = q.filter(
            (Tla3bnyMatch.home_team_id == team_id)
            | (Tla3bnyMatch.away_team_id == team_id)
        )
    d = _parse_date(request.args.get("date"))
    if d:
        q = q.filter(Tla3bnyMatch.date == d)
    # A date window, so the home feed can pull "today onwards" and "before
    # today" separately and page outwards from today the way youthscores does.
    date_from = _parse_date(request.args.get("from"))
    if date_from:
        q = q.filter(Tla3bnyMatch.date >= date_from)
    date_to = _parse_date(request.args.get("to"))
    if date_to:
        q = q.filter(Tla3bnyMatch.date <= date_to)
    # Only fixtures with no date yet: the home feed's from/to windows can't
    # reach them, so it asks for them separately.
    if request.args.get("tbd") == "1":
        q = q.filter(Tla3bnyMatch.date.is_(None))

    ascending = request.args.get("order") == "asc"
    if ascending:
        # Competition, team and manage pages list fixtures oldest first and must
        # keep postponed "date TBD" ones (last). The home feed's from/to window
        # already drops them, since NULL never satisfies a date comparison.
        q = q.order_by(
            Tla3bnyMatch.date.is_(None),
            Tla3bnyMatch.date.asc(),
            Tla3bnyMatch.time.asc(),
        )
    else:
        # date IS NULL sorts TBD fixtures last — MySQL has no NULLS LAST.
        q = q.order_by(
            Tla3bnyMatch.date.is_(None),
            Tla3bnyMatch.date.desc(),
            Tla3bnyMatch.time.desc(),
        )
    # Always bound the result set — an unfiltered call must not stream the whole
    # matches table. Callers that need more page with limit + from/to windows.
    limit = request.args.get("limit", type=int)
    q = q.limit(min(limit, 500) if limit else 500)
    rows = q.all()
    # The dateless tail (a postponed round waiting for new dates) has nothing
    # to sort on in SQL, so order it by round here: stage, then round number.
    first_tbd = next((i for i, m in enumerate(rows) if m.date is None), len(rows))
    rows[first_tbd:] = sorted(rows[first_tbd:], key=_round_sort_key)
    return jsonify([m.to_dict() for m in rows])


_ROUND_NUM = re.compile(r"\d+")


def _round_sort_key(m):
    """Sub-competition (so a cross-competition list keeps each one together),
    stage order, then the number in the round label ("الجولة 10" after
    "الجولة 9", not before it as plain text would), then kickoff and id."""
    num = _ROUND_NUM.search((m.round or "").translate(_ARABIC_DIGITS))
    return (
        m.competition_id,
        m.competition_age_id or 0,
        m.stage.stage_order if m.stage else 0,
        int(num.group()) if num else float("inf"),
        m.round or "",
        m.time or "~",
        m.id,
    )


@tla3bny_bp.get("/matches/<int:match_id>")
def get_match(match_id: int):
    match = Tla3bnyMatch.query.get_or_404(match_id)
    resp = jsonify(match.to_dict(include_events=True))
    # A match's score and events change during play, so keep the public cache
    # window short — an organizer's edit should reach the public view within
    # seconds, not the blueprint-default 30s + 120s stale window. Authed reads
    # send no-store and bypass caching (handled by the blueprint after_request).
    if not request.headers.get("Authorization"):
        resp.headers["Cache-Control"] = "public, max-age=5, stale-while-revalidate=10"
    return resp


def _validate_match_teams(comp_id, age_id, home_id, away_id):
    if not home_id or not away_id or not age_id:
        return "home_team_id, away_team_id and age_category_id are required"
    if home_id == away_id:
        return "Home and away teams must differ"
    for tid in (home_id, away_id):
        if not Tla3bnyCompetitionTeam.query.filter_by(
            competition_id=comp_id, team_id=tid, age_category_id=age_id
        ).first():
            return f"Team {tid} is not registered in this competition/age"
    return None


@tla3bny_bp.post("/matches")
@auth.login_required
def create_match():
    data = request.get_json(silent=True) or {}
    comp_id = _int(data.get("competition_id"))
    if not comp_id or not auth.can_enter_match_data(auth.current_user(), comp_id):
        return _forbid()
    Tla3bnyCompetition.query.get_or_404(comp_id)
    # Prefer competition_age_id; derive age_category_id from the sub-competition.
    cage_id = _int(data.get("competition_age_id"))
    cage = Tla3bnyCompetitionAge.query.get(cage_id) if cage_id else None
    age_id = cage.age_category_id if cage else _int(data.get("age_category_id"))
    home_id = _int(data.get("home_team_id"))
    away_id = _int(data.get("away_team_id"))
    err = _validate_match_teams(comp_id, age_id, home_id, away_id)
    if err:
        return _err(err, 409)
    time_, terr = _parse_time_or_error(data.get("time"))
    if terr:
        return _err(terr, 400)
    match = Tla3bnyMatch(
        competition_id=comp_id,
        age_category_id=age_id,
        competition_age_id=cage_id,
        stage_id=_int(data.get("stage_id")),
        group_id=_int(data.get("group_id")),
        home_team_id=home_id,
        away_team_id=away_id,
        date=_parse_date(data.get("date")),
        time=time_,
        venue=_clip(data.get("venue"), 255),
        round=_clip(data.get("round"), 120),
        status="scheduled",
    )
    db.session.add(match)
    db.session.commit()
    return jsonify(match.to_dict()), 201


@tla3bny_bp.put("/matches/<int:match_id>")
@auth.login_required
def update_match(match_id: int):
    match = Tla3bnyMatch.query.get_or_404(match_id)
    if not auth.can_enter_match_data(auth.current_user(), match.competition_id):
        return _forbid()
    data = request.get_json(silent=True) or {}
    if "status" in data and data.get("status") not in codes.TLA3BNY_MATCH_STATUS:
        return _err("Invalid match status", 400)
    # An unchanged legacy value passes through, so it can't block other edits.
    if "time" in data and data.get("time") != match.time:
        time_, terr = _parse_time_or_error(data.get("time"))
        if terr:
            return _err(terr, 400)
        match.time = time_
    was_finished = match.status in _FINISHED
    if "status" in data:
        new_status = data.get("status")
        # First kick-off: auto-seed the score to 0-0 so the live scoreboard
        # starts at 0 instead of null without the organizer having to type it.
        if new_status == "live" and match.home_score is None and match.away_score is None:
            match.home_score = 0
            match.away_score = 0
        match.status = new_status
        _stamp_finished(match)
    # Clip the free-text fields to their column lengths — an over-long value
    # would otherwise raise a DataError (500) and poison the session. Column
    # widths: venue String(255), round String(120).
    for field, maxlen in (("venue", 255), ("round", 120)):
        if field in data:
            setattr(match, field, _clip(data.get(field), maxlen))
    if "date" in data:
        d, derr = _parse_date_or_error(data.get("date"))
        if derr:
            return _err(derr, 400)
        match.date = d
    if "note" in data:
        match.note = _clip(data.get("note"), 512)
    for field in ("stage_id", "group_id"):
        if field in data:
            setattr(match, field, _int(data.get(field)))
    db.session.commit()
    # The final whistle: the score was already pushed as it changed, but followers
    # still get the final result once.
    if (not was_finished and match.status in _FINISHED
            and match.home_score is not None and match.away_score is not None):
        notifications.notify_tla3bny_match_result(match)
    return jsonify(match.to_dict())


@tla3bny_bp.delete("/matches/<int:match_id>")
@auth.login_required
def delete_match(match_id: int):
    match = Tla3bnyMatch.query.get_or_404(match_id)
    if not auth.can_enter_match_data(auth.current_user(), match.competition_id):
        return _forbid()
    db.session.delete(match)
    db.session.commit()
    return jsonify({"message": "deleted"})


# Upper bound on one bulk call — a sanity cap so a malformed/huge payload can't
# load tens of thousands of rows. A single round is a few dozen matches.
_BULK_MAX = 500


def _bulk_match_ids():
    """Parse and dedupe the match_ids list from the request body. Returns
    (ids, error_response); error_response is None when the ids are usable."""
    data = request.get_json(silent=True) or {}
    ids = list(dict.fromkeys(i for i in (_int(x) for x in (data.get("match_ids") or [])) if i))
    if not ids:
        return None, _err("match_ids is required", 400)
    if len(ids) > _BULK_MAX:
        return None, _err(f"Too many matches in one request (max {_BULK_MAX})", 400)
    return ids, None


@tla3bny_bp.patch("/matches/bulk")
@auth.login_required
def bulk_update_matches():
    """Apply the same schedule/placement (date, time, venue, stage, group) to
    several matches in one transaction. Only keys present in the body are
    touched. Every match is re-authorised individually, so a selection that
    strays into another competition is silently skipped rather than edited."""
    ids, err = _bulk_match_ids()
    if err:
        return err
    data = request.get_json(silent=True) or {}

    # Validate the date up-front so a bad value rejects the whole request
    # cleanly instead of editing some rows and 400-ing on others.
    new_date = None
    if "date" in data:
        new_date, derr = _parse_date_or_error(data.get("date"))
        if derr:
            return _err(derr, 400)

    new_time, terr = _parse_time_or_error(data.get("time"))
    if terr:
        return _err(terr, 400)

    user = auth.current_user()
    matches = Tla3bnyMatch.query.filter(Tla3bnyMatch.id.in_(ids)).all()
    updated = 0
    for match in matches:
        if not auth.can_enter_match_data(user, match.competition_id):
            continue
        if "date" in data:
            match.date = new_date
        if "time" in data:
            match.time = new_time
        if "venue" in data:
            match.venue = _clip(data.get("venue"), 255)
        if "round" in data:
            match.round = _clip(data.get("round"), 120)
        # Stage and group travel together on the client, but each is applied
        # only if sent — mirroring the single-match update.
        if "stage_id" in data:
            match.stage_id = _int(data.get("stage_id"))
        if "group_id" in data:
            match.group_id = _int(data.get("group_id"))
        updated += 1
    db.session.commit()
    return jsonify({"updated": updated, "skipped": len(ids) - updated})


@tla3bny_bp.post("/matches/bulk-delete")
@auth.login_required
def bulk_delete_matches():
    """Delete several matches in one transaction (clear a whole round whose
    fixtures changed). Each match is re-authorised individually; ids the caller
    can't edit are skipped. Permanent — tla3bny has no soft-delete."""
    ids, err = _bulk_match_ids()
    if err:
        return err
    user = auth.current_user()
    matches = Tla3bnyMatch.query.filter(Tla3bnyMatch.id.in_(ids)).all()
    deleted = 0
    for match in matches:
        if not auth.can_enter_match_data(user, match.competition_id):
            continue
        db.session.delete(match)
        deleted += 1
    db.session.commit()
    return jsonify({"deleted": deleted, "skipped": len(ids) - deleted})


@tla3bny_bp.post("/matches/<int:match_id>/result")
@auth.login_required
def enter_result(match_id: int):
    """Enter the score and/or events. Only the keys present in the body are
    touched: a missing score, ET/penalty score or ``events`` key is left as it is;
    an explicit null clears a score and an ``events`` list replaces the stored one.
    An assist links to its goal via related_temp_id, resolved after the goals are
    inserted. ``result_version`` (optional) refuses a save based on a stale copy."""
    match = Tla3bnyMatch.query.get_or_404(match_id)
    if not auth.can_enter_match_data(auth.current_user(), match.competition_id):
        return _forbid()
    # Serialise result saves on the match row, so the version check below and the
    # event rebuild can't interleave with another organizer's save.
    match = (
        Tla3bnyMatch.query.filter_by(id=match_id)
        .populate_existing().with_for_update().first_or_404()
    )
    if match.status in ("cancelled", "postponed"):
        return _err("لا يمكن إدخال نتيجة مباراة ملغاة أو مؤجلة", 409)
    data = request.get_json(silent=True) or {}
    base_version = _int(data.get("result_version"))
    if base_version is not None and base_version != (match.result_version or 0):
        return jsonify({
            "error": "تم تعديل نتيجة المباراة من منظّم آخر — حدّث الصفحة ثم أعد المحاولة",
            "code": "stale_result",
        }), 409
    replace_events = data.get("events") is not None
    events = data.get("events") or []

    # Validate that every event's team_id belongs to this match.
    valid_team_ids = {match.home_team_id, match.away_team_id} - {None}
    for ev in events:
        ev_team = _int(ev.get("team_id"))
        if ev_team is not None and ev_team not in valid_team_ids:
            return _err(
                f"team_id {ev_team} ليس أحد فريقَي هذه المباراة", 400
            )

    # And that every referenced player is eligible for one of the two teams —
    # otherwise an admin could attribute goals/cards to any player in the system,
    # polluting that player's cross-competition stats (see /analysis, player stats).
    referenced_pids = {_int(ev.get("player_id")) for ev in events} - {None}
    # A missed penalty: who took it is required, how it was missed must be a
    # known outcome, and a keeper (optional) only goes with a save. He is
    # checked against the other side below.
    for ev in events:
        if ev.get("event_type") != "missed_penalty":
            continue
        if _int(ev.get("player_id")) is None:
            return _err("حدد اللاعب الذي أهدر ضربة الجزاء", 400)
        if ev.get("penalty_outcome") not in codes.MISSED_PENALTY_OUTCOME:
            return _err("طريقة إهدار ضربة الجزاء غير صحيحة", 400)
        if ev.get("penalty_outcome") != "saved":
            ev["keeper_id"] = None
    keeper_evs = [ev for ev in events if ev.get("event_type") == "missed_penalty"
                  and _int(ev.get("keeper_id")) is not None]
    if referenced_pids or keeper_evs:
        eligible_pids: set[int] = set()
        eligible_by_team: dict[int, set[int]] = {}
        for tid in valid_team_ids:
            # Exclude hard-blocked players (unserved ban / disqualification): they
            # can't take the pitch, so a goal or card can't be attributed to them.
            eligible_by_team[tid] = {
                p["player_id"] for p in _lineup_eligible_players(match, tid)
                if not p["banned"]
            }
            eligible_pids |= eligible_by_team[tid]
        for ev in keeper_evs:
            other = next((t for t in valid_team_ids if t != _int(ev.get("team_id"))), None)
            if _int(ev.get("keeper_id")) not in eligible_by_team.get(other, set()):
                return _err("الحارس ليس من لاعبي الفريق المنافس", 400)
        bad = referenced_pids - eligible_pids
        if bad:
            return _err(
                f"لاعب غير مؤهل للعب في هذه المباراة (player_id {sorted(bad)[0]})",
                400,
            )

    # A coach can only be shown a card, and only for the team they're on. Former
    # staff stay valid so an old result can still be corrected after they leave.
    coach_evs = [ev for ev in events if _int(ev.get("coach_id")) is not None]
    if coach_evs:
        coach_team = {
            c.id: c.team_id for c in Tla3bnyCoach.query.filter(
                Tla3bnyCoach.id.in_({_int(ev.get("coach_id")) for ev in coach_evs})
            )
        }
        for ev in coach_evs:
            if ev.get("event_type") not in ("yellow", "second_yellow", "red"):
                return _err("المدرب يمكن أن يحصل على بطاقات فقط", 400)
            if _int(ev.get("player_id")) is not None:
                return _err("البطاقة تُسجَّل للاعب أو لمدرب وليس لكليهما", 400)
            ctid = coach_team.get(_int(ev.get("coach_id")))
            if ctid not in valid_team_ids or _int(ev.get("team_id")) != ctid:
                return _err("المدرب ليس ضمن الجهاز الفني لهذا الفريق", 400)

    # Substitution integrity. tla3bny is all friendly football, so every named
    # bench player may come on — but a player who leaves the pitch can't return,
    # only bench players may enter, and nobody enters or leaves twice. The manage
    # tab already filters its pickers this way; re-check here so a direct API call
    # can't record an impossible swap. Only enforced once a lineup is submitted —
    # without one there's no field/bench to validate against.
    sub_evs = [
        e for e in events
        if e.get("event_type") in ("substitution_in", "substitution_out")
    ]
    if sub_evs:
        slots_by_team: dict[int, tuple[set[int], set[int]]] = {}
        for lu in Tla3bnyLineup.query.filter_by(match_id=match.id).all():
            starters = {s.player_id for s in lu.slots
                        if s.player_id and not s.is_substitute}
            bench = {s.player_id for s in lu.slots
                     if s.player_id and s.is_substitute}
            slots_by_team[lu.team_id] = (starters, bench)
        for tid in valid_team_ids:
            starters, bench = slots_by_team.get(tid, (set(), set()))
            if not starters and not bench:
                continue  # no lineup for this team — nothing to validate against
            ins = [p for p in (
                _int(e.get("player_id")) for e in sub_evs
                if e.get("event_type") == "substitution_in"
                and _int(e.get("team_id")) == tid) if p is not None]
            outs = [p for p in (
                _int(e.get("player_id")) for e in sub_evs
                if e.get("event_type") == "substitution_out"
                and _int(e.get("team_id")) == tid) if p is not None]
            if len(set(ins)) != len(ins):
                return _err("لا يمكن أن يدخل اللاعب أكثر من مرة", 400)
            if len(set(outs)) != len(outs):
                return _err("لا يمكن أن يخرج اللاعب أكثر من مرة", 400)
            if any(pid not in bench for pid in ins):
                return _err("اللاعب الداخل يجب أن يكون من البدلاء", 400)
            on_field = starters | set(ins)
            if any(pid not in on_field for pid in outs):
                return _err("اللاعب الخارج يجب أن يكون في أرض الملعب", 400)

        # A player sent off can't be part of a later substitution, in or out.
        # This needs no lineup. Minute-aware, since events are entered out of
        # order: only a sub at or after the sending-off (or one where either
        # minute is missing) is refused.
        for tid in valid_team_ids:
            sent_off = _sent_off_minutes(events, tid)
            for e in sub_evs:
                pid = _int(e.get("player_id"))
                if _int(e.get("team_id")) != tid or pid not in sent_off:
                    continue
                at, minute = sent_off[pid], _int(e.get("minute"))
                if at is None or minute is None or minute >= at:
                    return _err("لا يمكن تبديل لاعب بعد طرده", 400)

    old_scores = _score_tuple(match)
    old_goals = _goal_counts(match.events)

    # A missing key leaves the stored value alone (saving an event must not erase
    # the extra-time/shootout score); an explicit null clears it.
    for suffix in ("", "_et", "_pen"):
        for side in ("home", "away"):
            field = f"{side}_score{suffix}"
            if field in data:
                setattr(match, field, _clamp_int(data.get(field), 0, 99))

    # Consistency of the optional ET / penalty lines. A knockout winner is derived
    # from these, so reject impossible combinations rather than store them (nothing
    # is committed yet — the event rebuild is below). Each field may be None, so
    # every comparison is guarded.
    hs, aws = match.home_score, match.away_score
    het, aet = match.home_score_et, match.away_score_et
    hp, ap = match.home_score_pen, match.away_score_pen
    # ET is cumulative from kick-off, so it can't be below the 90-minute score.
    if (het is not None and hs is not None and het < hs) or (
            aet is not None and aws is not None and aet < aws):
        return _err("نتيجة الوقت الإضافي لا يمكن أن تقل عن نتيجة الوقتين", 400)
    # A shootout only breaks a level score, and can't itself end level.
    if hp is not None and ap is not None:
        base_home = het if het is not None else hs
        base_away = aet if aet is not None else aws
        if (base_home is not None and base_away is not None
                and base_home != base_away):
            return _err("ركلات الترجيح تُسجَّل فقط عند التعادل", 400)
        if hp == ap:
            return _err("ركلات الترجيح لا يمكن أن تنتهي بالتعادل", 400)

    was_finished = match.status in ("completed", "finished")
    # Rebuild the event set in one transaction. If any insert fails (bad enum,
    # dangling related_event_id, …) roll back so the old events aren't left
    # deleted and the session isn't handed on in a broken state.
    try:
        if replace_events:
            Tla3bnyMatchEvent.query.filter_by(match_id=match.id).delete()
        match.result_version = (match.result_version or 0) + 1
        db.session.flush()

        temp_map: dict = {}
        pending_assists = []
        for ev in events:
            etype = ev.get("event_type")
            if not etype:
                continue
            if etype == "assist" and ev.get("related_temp_id"):
                pending_assists.append(ev)
                continue
            obj = Tla3bnyMatchEvent(
                match_id=match.id,
                player_id=_int(ev.get("player_id")),
                coach_id=_int(ev.get("coach_id")),
                team_id=_int(ev.get("team_id")),
                event_type=etype,
                minute=_clamp_int(ev.get("minute"), 0, 130),
                is_extra_time=bool(ev.get("is_extra_time", False)),
                is_own_goal=bool(ev.get("is_own_goal", False)),
                is_penalty=bool(ev.get("is_penalty", False)),
                kick_order=_int(ev.get("kick_order")),
                is_winning_kick=bool(ev.get("is_winning_kick", False)),
                penalty_outcome=(ev.get("penalty_outcome")
                                 if etype == "missed_penalty" else None),
                keeper_id=(_int(ev.get("keeper_id"))
                           if etype == "missed_penalty" else None),
            )
            db.session.add(obj)
            db.session.flush()
            if ev.get("temp_id"):
                temp_map[ev["temp_id"]] = obj.id

        for ev in pending_assists:
            db.session.add(
                Tla3bnyMatchEvent(
                    match_id=match.id,
                    player_id=_int(ev.get("player_id")),
                    team_id=_int(ev.get("team_id")),
                    event_type="assist",
                    minute=_clamp_int(ev.get("minute"), 0, 130),
                    related_event_id=temp_map.get(ev.get("related_temp_id")),
                    is_extra_time=bool(ev.get("is_extra_time", False)),
                )
            )

        # Only auto-finish a scheduled match, and only once it has a score. Live
        # matches stay live (the admin updates status separately via the match-info
        # save), and already-finished matches keep their status when corrected.
        if (match.status == "scheduled"
                and match.home_score is not None and match.away_score is not None):
            match.status = codes.TLA3BNY_MATCH_STATUS_FINISHED
        _stamp_finished(match)
        event_type = "result_corrected" if was_finished else "result_entered"
        _log(event_type, "match", match.id, {
            "home_team_id": match.home_team_id,
            "away_team_id": match.away_team_id,
            "home_team": match.home_team.display_name() if match.home_team else None,
            "away_team": match.away_team.display_name() if match.away_team else None,
            "home_score": match.home_score,
            "away_score": match.away_score,
        }, competition_id=match.competition_id)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    # Immediate push to this competition's followers (organizers enter live) — only
    # when the score changed or the match just finished. Every save re-sends the
    # whole result, so a card or substitution must not re-announce it.
    if match.home_score is not None and match.away_score is not None:
        just_finished = not was_finished and match.status in _FINISHED
        if just_finished or _score_tuple(match) != old_scores:
            notifications.notify_tla3bny_match_result(match)
        # Ping the followers of each player who has a new goal (a parent following
        # their child). Own goals excluded.
        scorer_ids = {
            pid for pid, n in _goal_counts(match.events).items()
            if n > old_goals.get(pid, 0)
        }
        if scorer_ids:
            players = {p.id: p.name or "" for p in
                       Tla3bnyPlayer.query.filter(Tla3bnyPlayer.id.in_(scorer_ids)).all()}
            scorers = {pid: players.get(pid, "") for pid in scorer_ids}
            notifications.notify_tla3bny_player_goals(match, scorers)
    return jsonify(match.to_dict(include_events=True))


def _score_tuple(match: "Tla3bnyMatch") -> tuple:
    return (match.home_score, match.away_score, match.home_score_et,
            match.away_score_et, match.home_score_pen, match.away_score_pen)


def _sent_off_minutes(events: list[dict], team_id: int) -> dict[int, int | None]:
    """player_id -> the minute he was sent off (None when that card has no
    minute): a red, a second yellow, or his second plain yellow. Read from a
    result body's events. Mirrors sentOffMinutes in the match page."""
    cards = [
        e for e in events
        if e.get("event_type") in ("yellow", "second_yellow", "red")
        and _int(e.get("team_id")) == team_id
        and _int(e.get("player_id")) is not None
        and _int(e.get("coach_id")) is None
    ]
    # Time order, with no minute last, so "second yellow" means the later one.
    cards.sort(key=lambda e: (_int(e.get("minute")) if _int(e.get("minute")) is not None else 999))
    out: dict[int, int | None] = {}
    yellows: dict[int, int] = defaultdict(int)
    for e in cards:
        pid = _int(e.get("player_id"))
        if pid in out:
            continue
        if e.get("event_type") == "yellow":
            yellows[pid] += 1
            if yellows[pid] < 2:
                continue
        out[pid] = _int(e.get("minute"))
    return out


def _goal_counts(events) -> dict[int, int]:
    """player_id → goals scored (own goals excluded)."""
    counts: dict[int, int] = defaultdict(int)
    for e in events:
        if e.event_type == "goal" and not e.is_own_goal and e.player_id:
            counts[e.player_id] += 1
    return counts


# ── lineups ──────────────────────────────────────────────────────────────────

def _oldest_birth_year(age_category) -> int | None:
    """The oldest birth year an age category admits. Prefer the explicit column,
    but fall back to the numeric age label (e.g. "2013") when it isn't set — the
    same fallback teams_by_age uses. Without this, a bracket whose
    oldest_birth_year is null would disable the guest age gate entirely and let
    provably over-age players from sibling teams guest down."""
    if age_category is None:
        return None
    if age_category.oldest_birth_year is not None:
        return age_category.oldest_birth_year
    try:
        return int(age_category.label)
    except (TypeError, ValueError):
        return None


def _stamp_finished(match: "Tla3bnyMatch") -> None:
    """Record the immutable UTC finish time the first time a match enters a finished
    state. Never overwritten, so later result corrections, rescheduling, or the live
    stopwatch can't move it (unlike ``updated_at``)."""
    if match.status in _FINISHED and match.finished_at is None:
        match.finished_at = _utcnow()


def _match_finish_key(m: "Tla3bnyMatch") -> tuple:
    """A single, immutable chronological order over finished matches: when the match
    first finished (``finished_at``), then id. Used for BOTH picking a team's latest
    finished match (the ban anchor) and comparing "after" — one ordering, so the two
    can't disagree. ``finished_at`` doesn't depend on the local match date, so dated
    and undated fixtures order consistently; a match missing it (e.g. an explicit,
    not-yet-finished anchor) sorts earliest via ``datetime.min``."""
    return (m.finished_at or datetime.min, m.id)


def _match_is_after(m: "Tla3bnyMatch", anchor: "Tla3bnyMatch") -> bool:
    """Is match ``m`` finished after the ``anchor`` match, by the immutable finish
    order? Pairwise, so an anchor with no finish time can't force everything before it."""
    return _match_finish_key(m) > _match_finish_key(anchor)


def _player_competition_team_id(competition_id: int, player_id: int) -> int | None:
    """The team a player is approved on in this competition — the team whose
    fixtures serve that player's match ban. ``None`` if not on an approved roster
    (e.g. removed after the ban), so the caller can fall back. Ordered by entry id so
    a doubly-rostered player resolves to the *same* team at ban-creation and at
    check time (otherwise the anchor wouldn't belong to the counted team)."""
    row = (
        db.session.query(Tla3bnyCompetitionTeam.team_id)
        .join(
            Tla3bnyCompetitionPlayer,
            Tla3bnyCompetitionPlayer.competition_team_id == Tla3bnyCompetitionTeam.id,
        )
        .filter(
            Tla3bnyCompetitionTeam.competition_id == competition_id,
            Tla3bnyCompetitionPlayer.player_id == player_id,
            Tla3bnyCompetitionPlayer.status == "approved",
        )
        .order_by(Tla3bnyCompetitionTeam.id)
        .first()
    )
    return row[0] if row else None


def _team_finished_matches(competition_id: int, team_id: int) -> list["Tla3bnyMatch"]:
    """All of a team's finished matches in a competition (dated or not)."""
    return Tla3bnyMatch.query.filter(
        Tla3bnyMatch.competition_id == competition_id,
        Tla3bnyMatch.status.in_(_FINISHED),
        or_(Tla3bnyMatch.home_team_id == team_id,
            Tla3bnyMatch.away_team_id == team_id),
    ).all()


def _ban_matches_served(
    finished: list["Tla3bnyMatch"],
    anchor: "Tla3bnyMatch | None",
) -> int:
    """How many of the banned player's team matches have been played since the ban.

    Anchored (the normal case): every finished match after the anchor — the match the
    ban starts after — in the team's fixture order. A fixed reference point, so
    same-day and undated matches order correctly and no timezone skew can miscount.

    No anchor: the ban was issued before the team had played (so *every* finished
    match is genuinely after it — serve from the first match onward), or it's a legacy
    pre-anchor ban. Count all the team's finished matches. We deliberately use no match
    timestamp here: a match's ``updated_at`` is refreshed by unrelated writes — the
    live stopwatch, score corrections, rescheduling — so it can't stand in for "played
    after the ban". (A legacy ban issued mid-season may therefore over-count and clear
    early; bounded and historical — every new ban carries an anchor once the team has
    played.)"""
    if anchor is not None:
        return sum(1 for m in finished if _match_is_after(m, anchor))
    return len(finished)


def _blocked_player_reasons(match: "Tla3bnyMatch", team_id: int) -> dict[int, str]:
    """Players who are HARD-blocked from ``team_id``'s lineup for this match, by an
    active punishment: a disqualification (of the player, or of the whole team), or
    a match ban whose ``matches`` count isn't served yet.

    A ban is served by the banned player's OWN team's fixtures — resolved from the
    roster and anchored to the ban's ``match_id`` — not by ``team_id``'s fixtures.
    So a banned player can't dodge the ban by guesting for another team, and the
    count is the same whichever lineup we're checking.

    Returns ``{player_id: arabic_reason}``. Coaches aren't in lineups, so coach
    punishments never appear here."""
    puns = Tla3bnyPunishment.query.filter(
        Tla3bnyPunishment.competition_id == match.competition_id,
        Tla3bnyPunishment.punishment_type.in_(("match_ban", "disqualification")),
    ).all()

    team_disqualified = any(
        p.punishment_type == "disqualification" and p.team_id == team_id for p in puns)
    disqualified_players = {
        p.player_id for p in puns
        if p.punishment_type == "disqualification" and p.player_id}
    ban_puns = [p for p in puns if p.punishment_type == "match_ban" and p.player_id]

    reasons: dict[int, str] = {}
    finished_by_team: dict[int, list] = {}  # cache: banned player's team → fixtures
    team_of_player: dict[int, int | None] = {}  # cache: player → own team (one query each)
    for p in ban_puns:
        if not p.matches:
            continue
        if p.player_id not in team_of_player:
            team_of_player[p.player_id] = _player_competition_team_id(
                match.competition_id, p.player_id)
        own_team_id = team_of_player[p.player_id]
        if own_team_id is None:
            own_team_id = team_id  # no approved roster row — enforce on this lineup
        if own_team_id not in finished_by_team:
            finished_by_team[own_team_id] = _team_finished_matches(
                match.competition_id, own_team_id)
        anchor = p.match if p.match_id else None
        served = _ban_matches_served(finished_by_team[own_team_id], anchor)
        remaining = p.matches - served
        if remaining > 0:
            reasons[p.player_id] = f"موقوف — باقٍ {remaining} من {p.matches} مباريات"
    # Disqualification overrides a ban count (permanent until removed).
    for pid in disqualified_players:
        reasons[pid] = "مستبعد من البطولة"
    if team_disqualified:
        # A sentinel the caller applies to every candidate on this team.
        reasons[0] = "الفريق مستبعد من البطولة"
    return reasons


def _lineup_eligible_players(match: "Tla3bnyMatch", team_id: int) -> list[dict]:
    """Players a coach may include in the lineup for this match.

    Primary roster: all players approved for this competition entry.
    Guest players: active members of any other team at the same academy
      whose birth year is >= the competition age's oldest_birth_year (younger
      players playing up is allowed; older players playing down is not) AND
      who are approved on an entry in the *same sub-competition track* as this
      match (same sub-competition name) — a 2015-"Class A" player may guest into
      2013-"Class A" matches but never 2013-"Class B".
    """
    team = Tla3bnyTeam.query.get_or_404(team_id)
    academy_id = team.academy_id

    # Oldest birth year allowed by this competition's age category (label
    # fallback, so a year-less bracket still gates guests).
    oldest_birth_year: int | None = _oldest_birth_year(match.age_category)

    # Primary: approved competition players.
    entry = Tla3bnyCompetitionTeam.query.filter_by(
        competition_id=match.competition_id, team_id=team_id
    ).first()
    approved_cp = (
        Tla3bnyCompetitionPlayer.query.filter_by(
            competition_team_id=entry.id, status="approved"
        ).all()
        if entry
        else []
    )
    seen: set[int] = set()
    result = []
    for cp in approved_cp:
        p = cp.player
        if not p or cp.player_id in seen:
            continue
        seen.add(cp.player_id)
        result.append({
            "player_id": cp.player_id,
            "player_name": p.name,
            "photo_path": p.photo_path,
            "position": p.position,
            "dob": p.dob.isoformat() if p.dob else None,
            "status": "approved",
            "rejection_reason": None,
            "guest": False,
            "guest_team": None,
        })

    # Guests: players from younger teams at the same academy.
    # A team is "younger" if its age category's oldest_birth_year >= the match's
    # oldest_birth_year (higher birth year = more recently born = younger).
    # A team's category is only a hint, though: players are added to teams without
    # an age check, so a "younger" team can still carry a provably over-age member.
    # The individual DOB check below is therefore applied to everyone.
    academy_teams = Tla3bnyTeam.query.filter(
        Tla3bnyTeam.academy_id == academy_id,
        Tla3bnyTeam.id != team_id,
    ).all()
    # Guesting is confined to the match's sub-competition "track". Sub-competitions
    # are identified by name within a competition ("Class A" at 2013 and "Class A"
    # at 2015 are the same track; "Class B" is a different one). The organizer wants
    # cross-age only *within* a track: a 2015-A player may play 2013-A matches but
    # not 2013-B, and vice-versa. track_cage_ids = the sub-competitions sharing the
    # match's name. Left None (no restriction) for legacy/unnamed matches that don't
    # resolve to a named sub-competition, preserving the old competition-wide rule.
    track_cage_ids: set[int] | None = None
    match_cage = match.rules
    track_name = (match_cage.name or "").strip() if match_cage else ""
    if match_cage and track_name and match.competition:
        track_cage_ids = {
            a.id for a in match.competition.ages
            if (a.name or "").strip() == track_name
        }

    # A guest must be an APPROVED player in *this* competition on one of the academy's
    # own entries — guesting is cross-age within the competition, not a way to field a
    # player who was never registered/approved (which would dodge the papers, the
    # national-ID clash check, and the roster/priced caps). Collect the approved ids
    # across the academy's other entries once (also avoids a per-player lookup).
    academy_team_ids = [t.id for t in academy_teams]
    # Batch-fetch competition entries for the academy's other teams so we can
    # check each team's sub-competition slot without per-team queries.
    other_team_entries: dict[int, "Tla3bnyCompetitionTeam"] = {}
    if academy_team_ids:
        for _e in Tla3bnyCompetitionTeam.query.filter(
            Tla3bnyCompetitionTeam.competition_id == match.competition_id,
            Tla3bnyCompetitionTeam.team_id.in_(academy_team_ids),
        ).all():
            other_team_entries[_e.team_id] = _e
    # The primary team's sub-competition slot — same cage_id means the same bracket.
    primary_cage_id = entry.competition_age_id if entry else None
    # Exclude same-bracket siblings from the approved-guest pool so the pre-fetch
    # query already reflects the refined set.
    guest_eligible_team_ids = [
        tid for tid in academy_team_ids
        if not (
            primary_cage_id is not None
            and other_team_entries.get(tid) is not None
            and other_team_entries[tid].competition_age_id == primary_cage_id
        )
    ]
    approved_guest_ids: set[int] = set()
    if guest_eligible_team_ids:
        guest_q = (
            db.session.query(Tla3bnyCompetitionPlayer.player_id)
            .join(
                Tla3bnyCompetitionTeam,
                Tla3bnyCompetitionPlayer.competition_team_id
                == Tla3bnyCompetitionTeam.id,
            )
            .filter(
                Tla3bnyCompetitionTeam.competition_id == match.competition_id,
                Tla3bnyCompetitionTeam.team_id.in_(guest_eligible_team_ids),
                Tla3bnyCompetitionPlayer.status == "approved",
            )
        )
        if track_cage_ids is not None:
            # Same-track only: the guest's entry must belong to a sub-competition
            # with the same name as the match's.
            guest_q = guest_q.filter(
                Tla3bnyCompetitionTeam.competition_age_id.in_(track_cage_ids)
            )
        approved_guest_ids = {r[0] for r in guest_q.all()}
    for other_team in academy_teams:
        # Two academy teams registered in the same sub-competition bracket are NOT
        # guest-eligible for each other: guesting is cross-age only, not a way to
        # pool two same-bracket rosters into one lineup.
        other_entry = other_team_entries.get(other_team.id)
        if (primary_cage_id is not None
                and other_entry is not None
                and other_entry.competition_age_id == primary_cage_id):
            continue
        team_birth_year: int | None = _oldest_birth_year(other_team.age_category)
        # If the team's own age category is already younger, all its active
        # members are eligible regardless of individual DOB.
        team_is_younger = (
            oldest_birth_year is None
            or (team_birth_year is not None and team_birth_year >= oldest_birth_year)
        )
        for mem in Tla3bnyPlayerTeam.query.filter_by(
            team_id=other_team.id, end_date=None, status="active"
        ).all():
            p = mem.player
            if not p or p.id in seen:
                continue
            # Must be an approved participant in this competition (see above).
            if p.id not in approved_guest_ids:
                continue
            # Older players can never play down: reject anyone whose known birth
            # year is earlier than the age category allows — even from a team whose
            # own category is younger, since a squad can be mixed-age.
            if oldest_birth_year is not None and p.dob and p.dob.year < oldest_birth_year:
                continue
            # A sibling team that isn't itself younger can't be taken on trust: a
            # guest from it also needs a *known* DOB (an unknown age is not assumed
            # young enough). Genuinely younger teams still contribute unknown-DOB members.
            if not team_is_younger and not p.dob:
                continue
            seen.add(p.id)
            result.append({
                "player_id": p.id,
                "player_name": p.name,
                "photo_path": p.photo_path,
                "position": p.position,
                "dob": p.dob.isoformat() if p.dob else None,
                "status": "approved",
                "rejection_reason": None,
                "guest": True,
                "guest_team": other_team.display_name(),
            })

    # Hard-lock: flag players an active punishment bars from this lineup. The '0'
    # key is the "whole team disqualified" sentinel, applied to everyone.
    reasons = _blocked_player_reasons(match, team_id)
    team_reason = reasons.get(0)
    for r in result:
        reason = team_reason or reasons.get(r["player_id"])
        r["banned"] = reason is not None
        r["banned_reason"] = reason

    return result


@tla3bny_bp.get("/lineups/match/<int:match_id>/team/<int:team_id>/eligible-players")
@auth.login_required
def eligible_lineup_players(match_id: int, team_id: int):
    match = Tla3bnyMatch.query.get_or_404(match_id)
    # This exposes a team's full squad + guest-eligible players (names, DOB, photos)
    # and their ban status — private to the team's own staff and the organizer.
    user = auth.current_user()
    if not (auth.can_enter_match_data(user, match.competition_id)
            or auth.can_manage_team(user, team_id)):
        return _forbid()
    return jsonify(_lineup_eligible_players(match, team_id))


@tla3bny_bp.get("/lineups/match/<int:match_id>")
def get_match_lineups(match_id: int):
    lineups = Tla3bnyLineup.query.filter_by(match_id=match_id).all()
    resp = jsonify([l.to_dict() for l in lineups])
    # Short public cache so an edited lineup surfaces promptly (see get_match).
    if not request.headers.get("Authorization"):
        resp.headers["Cache-Control"] = "public, max-age=5, stale-while-revalidate=10"
    return resp


def _match_timer_state(match: "Tla3bnyMatch") -> dict:
    """The live stopwatch state: whether it's running and the total elapsed seconds
    right now (seconds banked + the current running segment)."""
    running = match.timer_started_at is not None
    elapsed = match.timer_elapsed or 0
    if running:
        elapsed += max(0, int((_utcnow() - match.timer_started_at).total_seconds()))
    return {"running": running, "elapsed_seconds": elapsed}


@tla3bny_bp.get("/matches/<int:match_id>/timer")
@auth.login_required
def get_match_timer(match_id: int):
    """The match stopwatch — organizer-only, never shown to the public."""
    match = Tla3bnyMatch.query.get_or_404(match_id)
    if not auth.can_enter_match_data(auth.current_user(), match.competition_id):
        return _forbid()
    return jsonify(_match_timer_state(match))


@tla3bny_bp.post("/matches/<int:match_id>/timer")
@auth.login_required
def set_match_timer(match_id: int):
    """Run the match stopwatch: ``action`` = start | pause | stop. Organizer-only.
    Any organizer of the competition (including data-entry) may run the clock."""
    match = Tla3bnyMatch.query.get_or_404(match_id)
    if not auth.can_enter_match_data(auth.current_user(), match.competition_id):
        return _forbid()
    action = (request.get_json(silent=True) or {}).get("action")
    now = _utcnow()
    if action == "start":
        if match.timer_started_at is None:
            match.timer_started_at = now
    elif action == "pause":
        if match.timer_started_at is not None:
            match.timer_elapsed = (match.timer_elapsed or 0) + max(
                0, int((now - match.timer_started_at).total_seconds()))
            match.timer_started_at = None
    elif action == "stop":
        match.timer_started_at = None
        match.timer_elapsed = 0
    else:
        return _err("invalid action")
    db.session.commit()
    return jsonify(_match_timer_state(match))


@tla3bny_bp.put("/lineups/match/<int:match_id>/team/<int:team_id>")
@auth.login_required
def save_lineup(match_id: int, team_id: int):
    match = Tla3bnyMatch.query.get_or_404(match_id)
    if team_id not in (match.home_team_id, match.away_team_id):
        return _err("Team is not part of this match")

    user = auth.current_user()
    is_admin = auth.can_enter_match_data(user, match.competition_id)
    is_team = auth.can_manage_team(user, team_id)
    if not (is_admin or is_team):
        return _forbid()

    rules = match.rules
    # Deadline applies to the team coach, not the competition admin.
    if is_team and not is_admin and rules and match.match_date:
        deadline = match.match_date - timedelta(minutes=rules.lineup_deadline_minutes)
        # Match times are local, so compare with local time: in UTC the deadline
        # would pass 2-3 hours late, after kick-off.
        if tla3bny_reminders.now_local() > deadline:
            return _err("Lineup submission deadline has passed", 409)

    data = request.get_json(silent=True) or {}
    slots = data.get("slots") or []
    starters = [s for s in slots if not s.get("is_substitute")]
    subs = [s for s in slots if s.get("is_substitute")]
    if rules:
        if len(starters) > rules.players_on_pitch:
            return _err(f"Too many starters (max {rules.players_on_pitch})", 409)
        if len(subs) > rules.max_substitutes:
            return _err(f"Too many substitutes (max {rules.max_substitutes})", 409)
        if len(slots) > rules.lineup_size:
            return _err(f"Lineup too large (max {rules.lineup_size})", 409)

    # Each player must be eligible: either approved on this team's competition
    # roster, or a younger guest from the same academy — and not hard-blocked by a
    # punishment (a match ban that isn't served, or a disqualification).
    eligible_list = _lineup_eligible_players(match, team_id)
    eligible = {p["player_id"] for p in eligible_list}
    blocked = {p["player_id"]: p["banned_reason"] for p in eligible_list if p.get("banned")}
    seen_pids: set[int] = set()
    for s in slots:
        pid = _int(s.get("player_id"))
        if pid and pid not in eligible:
            return _err("Lineup contains a player not eligible for this competition", 409)
        if pid and pid in blocked:
            return _err(f"لا يمكن إضافة لاعب معاقَب في التشكيلة: {blocked[pid]}", 409)
        if pid and pid in seen_pids:
            return _err("لا يمكن إضافة نفس اللاعب أكثر من مرة في التشكيلة", 409)
        if pid:
            seen_pids.add(pid)

    lineup = Tla3bnyLineup.query.filter_by(match_id=match_id, team_id=team_id).first()
    was_new = lineup is None  # only the first submission notifies, not every edit
    if not lineup:
        lineup = Tla3bnyLineup(match_id=match_id, team_id=team_id)
        db.session.add(lineup)
    lineup.formation = data.get("formation")
    if lineup.id:
        Tla3bnyLineupSlot.query.filter(Tla3bnyLineupSlot.lineup_id == lineup.id).delete()
    db.session.flush()
    for s in slots:
        db.session.add(
            Tla3bnyLineupSlot(
                lineup_id=lineup.id,
                position_slot=s.get("position_slot"),
                player_id=_int(s.get("player_id")),
                is_substitute=bool(s.get("is_substitute", False)),
            )
        )
    db.session.commit()
    if was_new:
        notifications.notify_tla3bny_lineup(match, Tla3bnyTeam.query.get(team_id))
    return jsonify(lineup.to_dict())


# ── standings / bracket / analysis ───────────────────────────────────────────
@tla3bny_bp.get("/standings")
def standings():
    comp_id = request.args.get("competition_id", type=int)
    age_id = request.args.get("age_category_id", type=int)
    cage_id = request.args.get("competition_age_id", type=int)
    if not comp_id or (not age_id and not cage_id):
        return _err("competition_id and age_category_id (or competition_age_id) are required")
    build = lambda: tables.standings_by_group(comp_id, age_id or 0, cage_id=cage_id)
    if _fresh_requested():
        return jsonify(build())
    key = f"t3:standings:{comp_id}:{cage_id or 0}:{age_id or 0}"
    return jsonify(cache.get_or_compute(key, 15, build))


@tla3bny_bp.get("/bracket")
def bracket():
    comp_id = request.args.get("competition_id", type=int)
    age_id = request.args.get("age_category_id", type=int)
    if not comp_id or not age_id:
        return _err("competition_id and age_category_id are required")
    build = lambda: tables.knockout_bracket(comp_id, age_id)
    if _fresh_requested():
        return jsonify(build())
    return jsonify(cache.get_or_compute(f"t3:bracket:{comp_id}:{age_id}", 15, build))


def _clean_sheet_keepers(matches) -> list[tuple["Tla3bnyMatch", int, int]]:
    """(match, team_id, keeper player_id) for every keeper credited with a
    clean sheet in `matches` — one row per keeper, so a match can give two.

    The keeper is the team's starter in the GK slot of its lineup (every
    tla3bny match has one), and also whoever replaced him: the player who came
    on in the same minute the keeper went off (paired like the match page
    pairs substitutions), following the chain if that one is replaced too.
    A clean sheet means the opponent scored nothing, counting extra time when
    it was played; a shootout doesn't count. A team with no GK starter in its
    lineup gets no keeper credited.
    """
    played = [m for m in matches
              if m.status in _FINISHED and m.home_score is not None and m.away_score is not None]
    if not played:
        return []
    keeper: dict[tuple[int, int], int] = {}
    for mid, tid, pid, slot in (
        db.session.query(Tla3bnyLineup.match_id, Tla3bnyLineup.team_id,
                         Tla3bnyLineupSlot.player_id, Tla3bnyLineupSlot.position_slot)
        .join(Tla3bnyLineupSlot, Tla3bnyLineupSlot.lineup_id == Tla3bnyLineup.id)
        .filter(Tla3bnyLineup.match_id.in_([m.id for m in played]),
                Tla3bnyLineupSlot.player_id.isnot(None),
                Tla3bnyLineupSlot.is_substitute.is_(False))
        .all()
    ):
        if (slot or "").strip().upper() == "GK":
            keeper.setdefault((mid, tid), pid)

    # Who replaced whom, per (match, team). Paired exactly as the match page
    # pairs them: each "in", in the order recorded, takes the first unpaired
    # "out" of the same team and minute.
    subs = (
        db.session.query(Tla3bnyMatchEvent)
        .filter(Tla3bnyMatchEvent.match_id.in_([m.id for m in played]),
                Tla3bnyMatchEvent.event_type.in_(["substitution_in", "substitution_out"]),
                Tla3bnyMatchEvent.player_id.isnot(None))
        .order_by(Tla3bnyMatchEvent.id)
        .all()
    )
    replaced_by: dict[tuple[int, int], dict[int, int]] = defaultdict(dict)  # out pid -> in pid
    used: set[int] = set()
    for ev_in in (e for e in subs if e.event_type == "substitution_in"):
        ev_out = next((o for o in subs if o.event_type == "substitution_out"
                       and o.match_id == ev_in.match_id and o.team_id == ev_in.team_id
                       and o.minute == ev_in.minute and o.id not in used), None)
        if ev_out is not None:
            used.add(ev_out.id)
            replaced_by[(ev_in.match_id, ev_in.team_id)].setdefault(
                ev_out.player_id, ev_in.player_id)

    def keepers_of(key: tuple[int, int]) -> list[int]:
        """The starting keeper, then each keeper who replaced the last one."""
        current = keeper.get(key)
        chain: list[int] = []
        while current and current not in chain:
            chain.append(current)
            current = replaced_by.get(key, {}).get(current)
        return chain

    out = []
    for m in played:
        home = m.home_score_et if m.home_score_et is not None else m.home_score
        away = m.away_score_et if m.away_score_et is not None else m.away_score
        for tid, conceded in ((m.home_team_id, away), (m.away_team_id, home)):
            if conceded == 0:
                out.extend((m, tid, pid) for pid in keepers_of((m.id, tid)))
    return out


def _clean_sheet_board(comp_id: int, age_id: int | None, cage_id: int | None) -> list[dict]:
    """Goalkeepers by clean sheets for a (competition, age|cage), shaped like
    the other /analysis boards; team_name is the side he kept them for."""
    q = Tla3bnyMatch.query.filter(Tla3bnyMatch.competition_id == comp_id,
                                  Tla3bnyMatch.status.in_(_FINISHED))
    q = (q.filter(Tla3bnyMatch.competition_age_id == cage_id) if cage_id
         else q.filter(Tla3bnyMatch.age_category_id == age_id))
    counts: dict[int, int] = defaultdict(int)
    team_of: dict[int, int] = {}
    for _m, tid, pid in _clean_sheet_keepers(q.all()):
        counts[pid] += 1
        team_of.setdefault(pid, tid)
    if not counts:
        return []
    players = {p.id: p for p in Tla3bnyPlayer.query.filter(Tla3bnyPlayer.id.in_(counts))}
    teams = {t.id: t for t in Tla3bnyTeam.query.filter(Tla3bnyTeam.id.in_(set(team_of.values())))}
    rows = []
    for pid, n in counts.items():
        p, t = players.get(pid), teams.get(team_of[pid])
        if not p:
            continue
        rows.append({
            "player_id": pid, "player_name": p.name, "photo_path": p.photo_path,
            "team_id": t.id if t else None,
            "team_name": t.display_name() if t else None,
            "academy_id": t.academy_id if t else None,
            "count": n,
        })
    rows.sort(key=lambda x: (-x["count"], (x["player_name"] or "").lower()))
    return rows


@tla3bny_bp.get("/analysis")
def analysis():
    comp_id = request.args.get("competition_id", type=int)
    age_id = request.args.get("age_category_id", type=int)
    cage_id = request.args.get("competition_age_id", type=int)
    if not comp_id or (not age_id and not cage_id):
        return _err(
            "competition_id and age_category_id (or competition_age_id) are required"
        )

    def build():
        out = _compute_analysis(comp_id, age_id, cage_id)
        out["clean_sheets"] = _clean_sheet_board(comp_id, age_id, cage_id)
        return out
    if _fresh_requested():
        return jsonify(build())
    key = f"t3:analysis:{comp_id}:{cage_id or 0}:{age_id or 0}"
    return jsonify(cache.get_or_compute(key, 15, build))


def _compute_analysis(comp_id: int, age_id: int | None, cage_id: int | None) -> dict:
    """Top scorers / assisters / cards / appearances for a (competition, age|cage)."""
    # Both "finished" and "completed" mean a result has been entered. Scope by
    # the specific sub-competition when given, so competitions that run several
    # sub-competitions in the same age don't pool their scorers onto one board.
    match_q = db.session.query(Tla3bnyMatch.id).filter(
        Tla3bnyMatch.competition_id == comp_id,
        Tla3bnyMatch.status.in_(_FINISHED),
    )
    if cage_id:
        match_q = match_q.filter(Tla3bnyMatch.competition_age_id == cage_id)
    else:
        match_q = match_q.filter(Tla3bnyMatch.age_category_id == age_id)
    match_ids = [row[0] for row in match_q.all()]

    goals: dict[int, int] = defaultdict(int)
    assists: dict[int, int] = defaultdict(int)
    yellows: dict[int, int] = defaultdict(int)
    reds: dict[int, int] = defaultdict(int)
    # A second yellow is a sending-off — count it as a red, matching the player
    # career-stats surface (players.py) so the two boards agree.
    _buckets = {
        "goal": goals,
        "assist": assists,
        "yellow": yellows,
        "red": reds,
        "second_yellow": reds,
    }

    # Matches each player took part in, for the scorers' tie-break. A lineup
    # slot says so, but so does any event: many results are entered without a
    # lineup, and a scorer can't be ranked as if he had played no matches.
    played: dict[int, set] = defaultdict(set)

    if match_ids:
        for mid, pid, etype, is_own in db.session.query(
            Tla3bnyMatchEvent.match_id,
            Tla3bnyMatchEvent.player_id,
            Tla3bnyMatchEvent.event_type,
            Tla3bnyMatchEvent.is_own_goal,
        ).filter(
            Tla3bnyMatchEvent.match_id.in_(match_ids),
            Tla3bnyMatchEvent.player_id.isnot(None),
            Tla3bnyMatchEvent.event_type.in_(list(_buckets)),
        ).all():
            played[pid].add(mid)
            # Own goals are not credited to the scorer in the top-scorers list,
            # matching youthscores' behaviour (same rule as MatchGoal.is_own_goal).
            if etype == "goal" and is_own:
                continue
            _buckets[etype][pid] += 1

    # Appearances: distinct matches a player has a lineup slot in.
    appearances: dict[int, int] = defaultdict(int)
    if match_ids:
        for pid, mid in db.session.query(
            Tla3bnyLineupSlot.player_id, Tla3bnyLineup.match_id,
        ).join(Tla3bnyLineup, Tla3bnyLineupSlot.lineup_id == Tla3bnyLineup.id).filter(
            Tla3bnyLineup.match_id.in_(match_ids),
            Tla3bnyLineupSlot.player_id.isnot(None),
        ).distinct().all():
            appearances[pid] += 1
            played[pid].add(mid)

    # Penalties in play: scored ones are goals flagged is_penalty, the rest are
    # missed_penalty events (shootout kicks have their own types and stay out).
    pen_scored: dict[int, int] = defaultdict(int)
    pen_missed: dict[int, int] = defaultdict(int)
    pen_saves: dict[int, int] = defaultdict(int)
    if match_ids:
        for mid, pid, etype, keeper_id in db.session.query(
            Tla3bnyMatchEvent.match_id,
            Tla3bnyMatchEvent.player_id,
            Tla3bnyMatchEvent.event_type,
            Tla3bnyMatchEvent.keeper_id,
        ).filter(
            Tla3bnyMatchEvent.match_id.in_(match_ids),
            or_(
                and_(Tla3bnyMatchEvent.event_type == "goal",
                        Tla3bnyMatchEvent.is_penalty.is_(True),
                        Tla3bnyMatchEvent.is_own_goal.is_(False)),
                Tla3bnyMatchEvent.event_type == "missed_penalty",
            ),
        ).all():
            if etype == "goal":
                if pid:
                    pen_scored[pid] += 1
                continue
            # A missed penalty puts both the taker and the keeper in the match,
            # for the scorers' tie-break (matches played).
            if pid:
                pen_missed[pid] += 1
                played[pid].add(mid)
            if keeper_id:
                pen_saves[keeper_id] += 1
                played[keeper_id].add(mid)

    # Batch-load all referenced players in one query.
    all_pids = set(goals) | set(assists) | set(yellows) | set(reds) | set(appearances)
    all_pids |= set(pen_scored) | set(pen_missed) | set(pen_saves)
    players: dict[int, Tla3bnyPlayer] = {}
    if all_pids:
        for p in (
            Tla3bnyPlayer.query
            .options(
                selectinload(Tla3bnyPlayer.memberships)
                .selectinload(Tla3bnyPlayerTeam.team)
            )
            .filter(Tla3bnyPlayer.id.in_(all_pids))
            .all()
        ):
            players[p.id] = p

    def _row(pid: int, count: int) -> dict:
        p = players.get(pid)
        if not p:
            return {}
        cur = p.current_membership()
        team = cur.team if cur else None
        return {
            "player_id": pid,
            "player_name": p.name,
            "photo_path": p.photo_path,
            "team_id": team.id if team else None,
            "team_name": team.display_name() if team else None,
            "academy_id": team.academy_id if team else None,
            "count": count,
        }

    def board(counter: dict[int, int]) -> list[dict]:
        rows = [_row(pid, cnt) for pid, cnt in counter.items() if pid in players]
        rows.sort(key=lambda x: (-x["count"], (x["player_name"] or "").lower()))
        return rows

    def appearances_board() -> list[dict]:
        rows = [_row(pid, cnt) for pid, cnt in appearances.items() if pid in players]
        rows.sort(key=lambda x: (-x["count"], (x["player_name"] or "").lower()))
        return rows

    def scorers_board() -> list[dict]:
        # Level on goals: fewer matches first (the same goals in less time),
        # then more goals + assists (the bigger share of his team's goals),
        # then by name. youthscores ranks its scorers the same way.
        rows = [_row(pid, cnt) for pid, cnt in goals.items() if pid in players]
        rows.sort(key=lambda x: (
            -x["count"],
            len(played[x["player_id"]]),
            -(x["count"] + assists.get(x["player_id"], 0)),
            (x["player_name"] or "").lower(),
        ))
        return rows

    return {
        "top_scorers": scorers_board(),
        "top_assisters": board(assists),
        "yellow_cards": board(yellows),
        "red_cards": board(reds),
        "appearances": appearances_board(),
        # Each taker's scored / missed penalties: most scored first, then
        # fewest missed. `count` is the scored number, like the other boards.
        "penalties": sorted(
            ({**_row(pid, pen_scored.get(pid, 0)),
              "scored": pen_scored.get(pid, 0), "missed": pen_missed.get(pid, 0)}
             for pid in set(pen_scored) | set(pen_missed) if pid in players),
            key=lambda x: (-x["scored"], x["missed"], (x["player_name"] or "").lower()),
        ),
        "penalty_saves": board(pen_saves),
        "penalty_totals": {"scored": sum(pen_scored.values()),
                           "missed": sum(pen_missed.values())},
    }
