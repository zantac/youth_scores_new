"""Match data entry for the admin panel (any signed-in admin).

Pick a competition, create/edit a match, set the score and status, and record
goals and cards. Scorers/carded players are resolved by name within the team —
an unknown name creates the player on the spot (the readme's "quick add"),
inheriting the age group's birth year, flagged unverified.

Standings need no explicit recompute: they are derived from match rows on read,
so saving a score updates every table that depends on it.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload
from flask import Blueprint, current_app, jsonify, request

from app.extensions import db
from app.models import (
    AgeGroup,
    ClubStaff,
    Coach,
    Competition,
    CompetitionTeam,
    Group,
    MatchCard,
    MatchGoal,
    MatchMissedPenalty,
    MatchPenaltyShootout,
    MatchPlayer,
    MatchSubstitution,
    Match,
    Player,
    PlayerTeam,
    Stage,
    StageTeam,
    Team,
    TeamCoach,
    Venue,
)
from app.models import codes
from app.api.manage import default_spell_start
from app.services import auth, knockout, notifications, venue_names
from app.services.db_errors import admin_db_error
from app.services.local_time import today_local

entry_bp = Blueprint("entry", __name__)
entry_bp.register_error_handler(SQLAlchemyError, admin_db_error)


# ── helpers ──────────────────────────────────────────────────────────────────

def _loc(ar, en):
    if not ar and not en:
        return None
    return {"ar": ar or "", "en": en or ""}


def _norm(s: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"[ً-ْـ]", "", s)
    s = s.translate(str.maketrans("أإآٱ", "اااا"))
    return re.sub(r"\s+", " ", s).strip()


# A looser key than _norm, for grouping likely-duplicate people: on top of the
# diacritic/alef folding above it also collapses the ya/alef-maqsura, the hamza
# seats, and ta-marbuta/ha — the spelling variants that make the quick-add flow
# create a second record for the same person.
_DUP_FOLD = str.maketrans({"ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه"})


def _dup_key(s: str) -> str:
    return _norm(s).translate(_DUP_FOLD)


def _team_name(t: Team, competition_id: int | None = None):
    """The name a squad shows under. The second name lives on the competition
    entry now: within a competition use that entry's; otherwise the most recent
    one that carries a name; failing both, the club's own name."""
    if competition_id is not None:
        entry = CompetitionTeam.query.filter_by(
            competition_id=competition_id, team_id=t.id).first()
    else:
        entry = (CompetitionTeam.query
                 .filter(CompetitionTeam.team_id == t.id,
                         CompetitionTeam.name_ar.isnot(None)
                         | CompetitionTeam.name_en.isnot(None))
                 .order_by(CompetitionTeam.id.desc()).first())
    na, ne = (entry.name_ar, entry.name_en) if entry else (None, None)
    return _loc(na or t.club.name_ar, ne or t.club.name_en) or {"ar": "", "en": ""}


def _team_name_lines(t: Team, competition_id: int | None = None):
    """(club name, alternative/second name or None) — both bilingual — so a
    caption can lead with the club and show its academy/sponsor alias after,
    instead of only one of the two. The alias is dropped when it just repeats the
    club name. Mirrors serializers._team_name_lines, but here the second name is
    read for a specific competition (the squad-news caption)."""
    if competition_id is not None:
        entry = CompetitionTeam.query.filter_by(
            competition_id=competition_id, team_id=t.id).first()
    else:
        entry = (CompetitionTeam.query
                 .filter(CompetitionTeam.team_id == t.id,
                         CompetitionTeam.name_ar.isnot(None)
                         | CompetitionTeam.name_en.isnot(None))
                 .order_by(CompetitionTeam.id.desc()).first())
    na, ne = (entry.name_ar, entry.name_en) if entry else (None, None)
    club = _loc(t.club.name_ar, t.club.name_en) or {"ar": "", "en": ""}
    alt = _loc(na, ne)
    if alt and alt["ar"] == club["ar"] and alt["en"] == club["en"]:
        alt = None
    return club, alt


def _team_name_inline_ar(t: Team, competition_id: int | None = None) -> str:
    """«النادي (الاسم البديل)» in Arabic — the club with its alias in brackets,
    or just the club when there is no distinct alias."""
    club, alt = _team_name_lines(t, competition_id)
    c = (club.get("ar") or "").strip()
    a = (alt.get("ar") or "").strip() if alt else ""
    return f"{c} ({a})" if a and a != c else c


def _default_stage(comp: Competition) -> Stage:
    stage = (
        Stage.query.filter_by(competition_id=comp.id)
        .filter(Stage.type != codes.STAGE_TYPE_KNOCKOUT)
        .order_by(Stage.stage_order)
        .first()
    )
    if stage:
        return stage
    stage = Stage.query.filter_by(competition_id=comp.id).order_by(Stage.stage_order).first()
    if stage:
        return stage
    # A competition with no stages yet — give it a league stage.
    stage = Stage(competition_id=comp.id, stage_order=1, type="league",
                  name_ar="الدوري", name_en="League")
    db.session.add(stage)
    db.session.flush()
    return stage


class PlayerNameError(Exception):
    """A name that doesn't say which player is meant."""


@entry_bp.errorhandler(PlayerNameError)
def _player_name_error(e: PlayerNameError):
    db.session.rollback()
    return jsonify({"error": str(e)}), 409


def _squad_rows(*team_ids: int) -> list[PlayerTeam]:
    return (PlayerTeam.query.filter(PlayerTeam.team_id.in_(team_ids))
            .options(joinedload(PlayerTeam.player))
            # Current spell first, so it is the one whose shirt number is shown.
            .order_by(PlayerTeam.end_date.isnot(None), PlayerTeam.id).all())


def _labels(rows: list[PlayerTeam]) -> dict[int, str]:
    """player id -> the name to show when entering a match. Players of one team who
    share a name get their shirt number and birth year, and the id that
    `_resolve_player` reads back; a name typed without it can't tell them apart."""
    spells: dict[int, PlayerTeam] = {}
    by_name: dict[tuple[int, str], set[int]] = {}
    for pt in rows:
        spells.setdefault(pt.player_id, pt)
        by_name.setdefault((pt.team_id, _norm(_pname(pt.player))), set()).add(pt.player_id)
    out = {pid: _pname(pt.player).strip() for pid, pt in spells.items()}
    for (_, name), ids in by_name.items():
        if not name or len(ids) < 2:
            continue
        for pid in ids:
            p = spells[pid].player
            shirt = spells[pid].shirt_number
            known = [f"#{shirt}"] if shirt is not None else []
            if p.birth_year:
                known.append(str(p.birth_year))
            out[pid] = f"{_pname(p).strip()} ({' · '.join(known)}) [{pid}]" if known \
                else f"{_pname(p).strip()} [{pid}]"
    return out


_LABEL_ID = re.compile(r"\[(\d+)\]$")


def _resolve_player(name: str, team: Team) -> Player | None:
    name = (name or "").strip()
    if not name:
        return None
    rows = _squad_rows(team.id)
    picked = _LABEL_ID.search(name)
    if picked:
        p = next((r.player for r in rows if r.player_id == int(picked.group(1))), None)
        # Never falls through to creating a player called "… [12]".
        if p is None or not name.startswith(_pname(p).strip()):
            raise PlayerNameError("هذا اللاعب لم يعد في الفريق بهذا الاسم، حدّث الصفحة واختره من جديد")
        return p
    target = _norm(name)
    found = {r.player_id: r.player for r in rows if _norm(_pname(r.player)) == target}
    if len(found) > 1:
        labels = _labels(rows)
        options = "، ".join(sorted(labels[pid] for pid in found))
        raise PlayerNameError(
            f"أكثر من لاعب بهذا الاسم في الفريق، اختر أحدهم من القائمة: {options}. "
            "وإن كانوا شخصًا واحدًا فادمجهم من صفحة اللاعبين المكررين")
    if found:
        return next(iter(found.values()))
    ag = db.session.get(AgeGroup, team.age_group_id)
    p = Player(
        full_name_ar=name,
        birth_year=ag.oldest_birth_year if ag else 2010,
        birth_year_verified=False,
    )
    db.session.add(p)
    db.session.flush()
    db.session.add(PlayerTeam(
        player_id=p.id, team_id=team.id,
        start_date=default_spell_start(), status="active",
    ))
    return p


def _side(match: Match, team_id: int) -> str:
    return "home" if team_id == match.home_team_id else "away"


def _pname(p) -> str:
    return (p.full_name_ar or p.full_name_en or "") if p else ""


# ── competition + team pickers ───────────────────────────────────────────────

@entry_bp.get("/api/admin/competitions")
@auth.login_required
def competitions():
    ages = {a.id: a for a in AgeGroup.query.all()}
    out = []
    for c in Competition.query.order_by(Competition.code, Competition.id).all():
        ag = ages.get(c.age_group_id)
        out.append({
            "id": c.id,
            "name": _loc(c.name_ar, c.name_en) or {"ar": "", "en": ""},
            "age": (ag.name_en or ag.name_ar) if ag else "",
            "sector": _loc(c.sector_ar, c.sector_en),
            "season": c.season.name_en or c.season.name_ar or "",
        })
    return jsonify({"competitions": out})


@entry_bp.get("/api/admin/competitions/<int:cid>/teams")
@auth.login_required
def competition_teams(cid: int):
    teams = (
        Team.query.join(CompetitionTeam)
        .filter(CompetitionTeam.competition_id == cid)
        .order_by(CompetitionTeam.id)
        .all()
    )
    return jsonify({"teams": [{
        "id": t.id,
        "name": _team_name(t, cid),
        # The club's own name too, so the picker can show the original alongside
        # the competition's alternative name (as the public view does).
        "club_name": _loc(t.club.name_ar, t.club.name_en),
        "logo": t.club.logo_url,
    } for t in teams]})


# Rough positional order (goalkeeper → defence → midfield → attack) so a squad
# reads top-to-bottom like a team sheet. Keys are folded (tashkeel/alef/ya/ta)
# codes and common Arabic labels; an unrecognised-but-present position groups by
# its own label after these, and a player with no position sorts last.
_POS_RANK = {
    "gk": 0, "حارس": 0, "حارس مرمي": 0, "حارس المرمي": 0, "goalkeeper": 0, "goalie": 0,
    "rb": 1, "lb": 1, "cb": 1, "مدافع": 1, "ظهير": 1, "ظهير ايمن": 1, "ظهير ايسر": 1,
    "قلب دفاع": 1, "defender": 1,
    "cdm": 2, "cm": 2, "cam": 2, "rm": 2, "lm": 2, "وسط": 2, "لاعب وسط": 2,
    "ارتكاز": 2, "صانع العاب": 2, "midfielder": 2,
    "rw": 3, "lw": 3, "جناح": 3, "جناح ايمن": 3, "جناح ايسر": 3, "winger": 3,
    "st": 4, "cf": 4, "مهاجم": 4, "راس حربه": 4, "forward": 4, "striker": 4,
}


def _pos_fold(s: str) -> str:
    return _norm(s).lower().replace("ى", "ي").replace("ة", "ه")


def _pos_sort_key(position: str, name: str):
    key = _pos_fold(position)
    if key in _POS_RANK:
        return (0, _POS_RANK[key], key, _norm(name))
    if key:
        return (1, 0, key, _norm(name))   # unknown position: group by its label
    return (2, 0, "", _norm(name))        # no position: last


@entry_bp.get("/api/admin/teams/<int:team_id>/players")
@auth.login_required
def team_players(team_id: int):
    """The team's registered players for line-up entry, each with its position,
    ordered like a team sheet: by position (GK → defence → midfield → attack),
    then alphabetically. Players with no position come last, alphabetical."""
    rows = _squad_rows(team_id)
    labels = _labels(rows)
    pos_of: dict[str, str] = {}
    for pt in rows:  # a player may have several spells, all with the same position
        p = pt.player
        if labels[p.id]:
            pos_of[labels[p.id]] = (p.position_ar or p.position_en or "").strip()
    players = [{"name": n, "position": pos} for n, pos in pos_of.items()]
    players.sort(key=lambda x: _pos_sort_key(x["position"], x["name"]))
    return jsonify({"players": players})


# ── matches ──────────────────────────────────────────────────────────────────

def _match_row(m: Match) -> dict:
    comp_id = m.stage.competition_id if m.stage else None
    return {
        "id": m.id,
        "date": m.match_date.strftime("%Y-%m-%d") if m.match_date else "",
        "time": m.match_date.strftime("%H:%M") if m.match_date else "",
        "week": m.week or "",
        "status": m.status,
        "home": {"id": m.home_team_id, "name": _team_name(m.home_team, comp_id),
                 "club_name": _loc(m.home_team.club.name_ar, m.home_team.club.name_en)},
        "away": {"id": m.away_team_id, "name": _team_name(m.away_team, comp_id),
                 "club_name": _loc(m.away_team.club.name_ar, m.away_team.club.name_en)},
        "home_score": m.home_score,
        "away_score": m.away_score,
        "stage_id": m.stage_id,
        "group_id": m.group_id,
        "stage_name": (m.stage.name_ar or m.stage.name_en) if m.stage else None,
        "group_name": (m.group.name_ar or m.group.name_en) if m.group else None,
        "venue": m.venue_ar or m.venue_en or "",
        "deleted_at": m.deleted_at.isoformat() if m.deleted_at else None,
    }


@entry_bp.get("/api/admin/competitions/<int:cid>/matches")
@auth.login_required
def competition_matches(cid: int):
    cutoff = datetime.utcnow() - timedelta(hours=24)
    all_m = (
        Match.query.join(Stage).filter(Stage.competition_id == cid)
        # Undated (TBD) fixtures collect at the end; is_(None) sorts False<True.
        .order_by(Match.match_date.is_(None), Match.match_date.desc(), Match.id).all()
    )
    # Include live matches and those soft-deleted within the 24-hour undo window.
    matches = [m for m in all_m if m.deleted_at is None or m.deleted_at >= cutoff]
    return jsonify({"matches": [_match_row(m) for m in matches]})


def _venue_key(s: str) -> str:
    """A spelling-insensitive key so the same ground groups together.

    Folds the differences that made one ground show up several times in the
    autocomplete: bidi marks and non-breaking space, tatweel, harakat, and the
    alef / ya / ta-marbuta variants (أإآ→ا, ى→ي, ة→ه). Case and repeated
    whitespace are folded too, which also handles Latin names.
    """
    s = s or ""
    s = (s.replace("‏", "").replace("‎", "")
          .replace(" ", " ").replace("ـ", ""))
    s = re.sub(r"[ً-ْ]", "", s)  # harakat / tanwin / sukun / shadda
    s = (s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
          .replace("ى", "ي").replace("ة", "ه"))
    return re.sub(r"\s+", " ", s).strip().lower()


@entry_bp.get("/api/admin/competitions/<int:cid>/match-venues")
@auth.login_required
def competition_match_venues(cid: int):
    """Venue-name suggestions for the entry form, scoped to ONE competition.

    Only the grounds already used on this competition's own matches, so the list
    stays short and relevant — empty for a brand-new competition, growing as
    fixtures are entered — instead of scanning every match in the database.
    Spelling variants are collapsed (preferring the registered directory's
    spelling, or the venue a spelling was linked to in the cleanup screen), and
    the free-text field still accepts any new ground.

    ``directory`` lists every registered venue's name: the photo import snaps
    its OCR text to these so an imported match saves the clean name and links.
    """
    venues = db.session.query(Venue.id, Venue.name_ar, Venue.name_en).all()
    directory = sorted({(ar or en).strip() for _, ar, en in venues if (ar or en) and (ar or en).strip()})

    stage_ids = [s.id for s in Stage.query.filter_by(competition_id=cid).all()]
    if not stage_ids:
        return jsonify({"venues": [], "directory": directory})

    vname = {vid: (ar or en or "").strip() for vid, ar, en in venues}
    typed: list[str] = []
    linked_to: dict[str, str] = {}  # spelling -> its linked venue's name
    for ar, en, vid in db.session.query(Match.venue_ar, Match.venue_en, Match.venue_id).filter(
            Match.stage_id.in_(stage_ids), Match.deleted_at.is_(None)).all():
        for t in (ar, en):
            if t and t.strip():
                typed.append(t.strip())
                if vid and vname.get(vid):
                    linked_to.setdefault(t.strip(), vname[vid])

    # Canonical spelling per ground — the registered directory's wins.
    canonical: dict[str, str] = {}
    for _, n_ar, n_en in venues:
        for n in (n_ar, n_en):
            if n and n.strip():
                canonical.setdefault(_venue_key(n), n.strip())

    # One entry per ground used in this competition: the linked venue's name, or
    # the directory's spelling, otherwise the most common way it was typed here.
    rep: dict[str, str] = {}
    for spelling, _ in Counter(typed).most_common():
        clean = linked_to.get(spelling) or canonical.get(_venue_key(spelling), spelling)
        rep.setdefault(_venue_key(clean), clean)

    return jsonify({"venues": sorted(set(rep.values())), "directory": directory})


# A match in one of these statuses may still gain or change its result, so while
# any remain in a round the digest waits. A ``scheduled`` match hasn't been
# played; a ``live`` one is in progress and its score can still move. Everything
# else (completed / postponed / cancelled) is final for this round.
_ROUND_BLOCKING_STATUSES = ("scheduled", "live")


def _round_state_from(status: str, scored: bool) -> str:
    """How a match counts toward its round being "settled":
      'scored'   — completed WITH both scores (a real result);
      'blocking' — still scheduled/live, OR completed but missing a score, so a
                   result is still pending and it holds the round back;
      'final'    — postponed/cancelled (settles nothing, but doesn't block).

    Treating a completed-but-unscored match as blocking is the point: a match's
    status can be set to completed independently of its scores, and without this
    the round would "settle" and auto-notify while a fixture has no scoreline.
    """
    if status == codes.MATCH_STATUS_COMPLETED:
        return "scored" if scored else "blocking"
    if status in _ROUND_BLOCKING_STATUSES:
        return "blocking"
    return "final"


def _round_settles_now(other_states, old_state: str, new_state: str) -> bool:
    """Whether this save is the one that makes its round "settled" for the first
    time. Settled = no ``blocking`` match left and at least one ``scored`` — so a
    round with a completed-but-unscored fixture is NOT settled, and an
    all-postponed/cancelled round settles nothing. Returns True only on the
    not-settled → settled transition, so re-saving a finished round is a no-op.
    ``other_states`` are the round-states of every *other* match in the round.
    """
    blocking_others = sum(1 for s in other_states if s == "blocking")
    scored_others = sum(1 for s in other_states if s == "scored")

    def settled(state: str) -> bool:
        blocking = blocking_others + (1 if state == "blocking" else 0)
        scored = scored_others + (1 if state == "scored" else 0)
        return blocking == 0 and scored >= 1

    return settled(new_state) and not settled(old_state)


def _auto_notify_round_if_settled(m: Match, old_status: str, old_scored: bool) -> None:
    """Auto-send the round-results digest the moment a round becomes settled —
    i.e. saving this match left NO match in the round still ``scheduled`` or
    ``live`` and at least one match completed. A scheduled (not-yet-played) or
    live (result may still change) match holds the digest back; completed /
    postponed / cancelled are all final.

    Fires on the transition into that settled state, and only for results that
    haven't been pushed yet, so neither a score correction nor re-opening and
    completing a match again re-notifies. Sends the same two pushes as the manual
    /notify-round action (the league digest plus a per-team result for each
    fixture). Best-effort: a failure here never breaks the save.

    A round is a round *of a stage*: every stage numbers its rounds from 1, so the
    same number in another stage is a different round.
    """
    week = (m.week or "").strip()
    if not week:
        return  # a match with no round/week isn't part of a digest
    try:
        comp = m.stage.competition if m.stage else None
        if comp is None:
            return
        round_matches = Match.query.filter(
            Match.stage_id == m.stage_id, Match.week == week,
            Match.deleted_at.is_(None),
        ).all()

        def _scored(rm) -> bool:
            return rm.home_score is not None and rm.away_score is not None

        # Round-state of every match *except* this one; m's own change
        # (old_status/old_scored → m.status/scores) is what may tip the round into
        # "settled". A completed-but-unscored fixture counts as blocking.
        other_states = [_round_state_from(rm.status, _scored(rm))
                        for rm in round_matches if rm.id != m.id]
        old_state = _round_state_from(old_status, old_scored)
        new_state = _round_state_from(m.status, _scored(m))
        if _round_settles_now(other_states, old_state, new_state):
            completed_ids = [rm.id for rm in round_matches
                             if rm.status == codes.MATCH_STATUS_COMPLETED and _scored(rm)]
            # Off the request thread: a round can be a dozen fixtures × 2 teams of
            # blocking FCM calls, which could otherwise exceed the request timeout
            # and fail the admin's match save.
            fresh_ids = _claim_results(completed_ids)
            if fresh_ids:
                notifications.dispatch_round_results(
                    comp.id, week, fresh_ids, stage_id=m.stage_id)
    except Exception:  # noqa: BLE001 - notifying must never break result entry
        db.session.rollback()  # the result itself is already committed
        current_app.logger.exception("auto round-notify failed for match %s", m.id)


def _claim_results(match_ids: list[int]) -> list[int]:
    """Mark results as pushed and return those that weren't yet. Claimed in SQL, so
    two admins finishing a round at the same moment don't both send it."""
    now = datetime.utcnow()
    fresh = [
        mid for mid in match_ids
        if Match.query.filter(Match.id == mid, Match.result_notified_at.is_(None))
        .update({"result_notified_at": now}, synchronize_session=False)
    ]
    db.session.commit()
    return fresh


@entry_bp.post("/api/admin/competitions/<int:cid>/notify-round")
@auth.role_required("editor")
def notify_round(cid: int):
    """Notify followers about a finished round.

    Sends ONE digest to the competition's followers, plus a per-match result to
    each playing team's followers (people who follow a club, not the league). The
    manual trigger the admin taps after entering a round's results. Editor+, since
    it broadcasts to users. Runs in dry-run (logs the payload) until Firebase
    credentials are set.
    """
    comp = db.session.get(Competition, cid)
    if comp is None:
        return jsonify({"error": "البطولة غير موجودة"}), 404
    j = request.get_json(silent=True) or {}
    week = (str(j.get("week") or "")).strip()
    if not week:
        return jsonify({"error": "اختر الجولة"}), 400

    stages = {s.id: s for s in Stage.query.filter_by(competition_id=cid).all()}
    stage_ids = list(stages)

    stage_id = _as_int(j.get("stage_id"))
    if j.get("stage_id") not in (None, "") and stage_id not in stages:
        return jsonify({"error": "الدور غير صحيح"}), 400

    # Optional group scope: for a competition split into groups, an admin can send
    # one group's round without waiting for the others. Absent → the whole round.
    group = None
    gid = j.get("group_id")
    if gid not in (None, ""):
        try:
            gid = int(gid)
        except (TypeError, ValueError):
            return jsonify({"error": "المجموعة غير صحيحة"}), 400
        group = db.session.get(Group, gid)
        if group is None or group.stage_id not in stages:
            return jsonify({"error": "المجموعة غير صحيحة"}), 400
        stage_id = group.stage_id

    mq = Match.query.filter(
        Match.stage_id.in_(stage_ids), Match.week == week,
        Match.deleted_at.is_(None),
        Match.status == codes.MATCH_STATUS_COMPLETED,
        # A completed match whose score isn't in yet would be announced as 0 - 0.
        Match.home_score.isnot(None), Match.away_score.isnot(None),
    )
    if stage_id is not None:
        mq = mq.filter(Match.stage_id == stage_id)
    if group is not None:
        mq = mq.filter(Match.group_id == group.id)
    completed = mq.all() if stage_ids else []
    if not completed:
        return jsonify({"error": "لا توجد مباريات مكتملة بنتيجة في هذه الجولة"}), 400
    if stage_id is None:
        # An older client doesn't say which stage. Each stage has its own round of
        # this number, so take the latest one rather than mixing them.
        stage_id = max({m.stage_id for m in completed},
                       key=lambda sid: (stages[sid].stage_order or 0, sid))
        completed = [m for m in completed if m.stage_id == stage_id]

    result = notifications.notify_round_results(
        comp, week, completed, group=group,
        stage=stages[stage_id] if len(stages) > 1 else None)
    if result.get("status") == "error":
        return jsonify({"error": "تعذّر إرسال الإشعار، حاول مرة أخرى"}), 500
    ids = [m.id for m in completed]
    _claim_results(ids)
    # Also notify followers of each team that played — the digest above only
    # reaches people who follow the whole competition. Two sends per match, so it
    # runs in the background instead of holding the request open.
    notifications.dispatch_round_results(cid, week, ids, digest=False)
    return jsonify({"notification": result, "count": len(ids)})


def _parse_dt(date_s: str, time_s: str) -> datetime | None:
    """None when either part doesn't parse. A bad time is not quietly turned into
    midnight, which would publish a wrong kick-off."""
    date_s = (date_s or "").strip()
    if not date_s:
        return None
    time_s = (time_s or "").strip() or "00:00"
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(f"{date_s} {time_s}", fmt)
        except ValueError:
            continue
    return None


def _live_duplicate(stage_id: int, home_id: int, away_id: int, exclude_id: int) -> bool:
    """Another live match with the same pairing in the same stage (soft-deleted
    ones don't count, so a deleted fixture can be re-created)."""
    return Match.query.filter(
        Match.stage_id == stage_id,
        Match.home_team_id == home_id,
        Match.away_team_id == away_id,
        Match.id != exclude_id,
        Match.deleted_at.is_(None),
    ).first() is not None


@entry_bp.post("/api/admin/competitions/<int:cid>/matches")
@auth.login_required
def create_match(cid: int):
    comp = db.session.get(Competition, cid)
    if comp is None:
        return jsonify({"error": "البطولة غير موجودة"}), 404
    j = request.get_json(silent=True) or {}

    home_id, away_id = _as_int(j.get("home_team_id")), _as_int(j.get("away_team_id"))
    if not home_id or not away_id or home_id == away_id:
        return jsonify({"error": "اختر فريقين مختلفين"}), 400
    # Both teams must be enrolled in this competition — otherwise an arbitrary
    # (or non-existent) team id lands in the competition's standings and public
    # feed. Enrolment already implies the right age group.
    enrolled = {
        ct.team_id for ct in CompetitionTeam.query.filter(
            CompetitionTeam.competition_id == cid,
            CompetitionTeam.team_id.in_([home_id, away_id]),
        ).all()
    }
    if home_id not in enrolled or away_id not in enrolled:
        return jsonify({"error": "أحد الفريقين غير مسجَّل في هذه البطولة"}), 400
    # A confirmed fixture may have no date yet (TBD). Only a date that was given
    # but does not parse is an error; a blank date stores NULL.
    date_s = (j.get("date") or "").strip()
    dt = _parse_dt(date_s, j.get("time")) if date_s else None
    if date_s and not dt:
        return jsonify({"error": "التاريخ أو الوقت غير صحيح"}), 400

    req_stage_id = j.get("stage_id")
    if req_stage_id:
        stage = Stage.query.filter_by(id=req_stage_id, competition_id=cid).first() or _default_stage(comp)
    else:
        stage = _default_stage(comp)
    req_group_id = _as_int(j.get("group_id")) or None
    # A group must belong to this match's stage, else its standings are skewed.
    if req_group_id and not Group.query.filter_by(id=req_group_id, stage_id=stage.id).first():
        return jsonify({"error": "المجموعة لا تنتمي لهذا الدور"}), 400
    # A stage that names its teams only plays those (no list: every team).
    listed = {st.team_id for st in StageTeam.query.filter_by(stage_id=stage.id)}
    if listed and not {home_id, away_id} <= listed:
        return jsonify({"error": "أحد الفريقين ليس من فرق هذا الدور"}), 400

    # Prevent duplicate fixtures: same stage, same pair of teams. Ignore
    # soft-deleted matches so a deleted fixture can be re-created.
    duplicate = Match.query.filter_by(
        stage_id=stage.id, home_team_id=home_id, away_team_id=away_id
    ).filter(Match.deleted_at.is_(None)).first()
    if duplicate:
        return jsonify({"error": "هذه المباراة موجودة بالفعل في هذا الدور"}), 409

    week = _text(j.get("week"))
    note = (_text(j.get("note")) or "")[:255] or None
    venue = _text(j.get("venue"))
    m = Match(
        stage_id=stage.id,
        group_id=req_group_id,
        home_team_id=home_id, away_team_id=away_id,
        match_date=dt, week=week,
        round_label_ar=(j.get("round") or None), round_label_en=(j.get("round") or None),
        venue_ar=venue, venue_id=venue_names.resolve_venue_id(venue), note_ar=note,
        status=(j.get("status") if j.get("status") in codes.MATCH_STATUS else "scheduled"),
    )
    db.session.add(m)
    db.session.commit()
    return jsonify(_match_detail(m)), 201


def _match_detail(m: Match) -> dict:
    # Same-named players are told apart here exactly as in the pickers, so what the
    # editor shows is what it can send back.
    labels = _labels(_squad_rows(m.home_team_id, m.away_team_id))

    def label(p) -> str:
        return (labels.get(p.id) or _pname(p)) if p else ""

    goals = [{
        "id": g.id, "team_id": g.team_id, "side": _side(m, g.team_id),
        "scorer": label(g.scorer),
        "assist": label(g.assist) or None,
        "minute": g.minute, "is_own_goal": g.is_own_goal, "is_penalty": g.is_penalty,
    } for g in sorted(m.goals, key=lambda x: (x.minute or 999))]
    cards = [{
        "id": c.id, "team_id": c.team_id, "side": _side(m, c.team_id),
        "player": label(c.player),
        "card_type": c.card_type, "minute": c.minute,
    } for c in sorted(m.cards, key=lambda x: (x.minute or 999))]
    subs = [{
        "id": s.id, "team_id": s.team_id, "side": _side(m, s.team_id),
        "player_out": label(s.player_out), "player_in": label(s.player_in),
        "minute": s.minute,
    } for s in sorted(m.substitutions, key=lambda x: (x.minute or 999))]
    # Grouped by side and split into the three squad roles, which is how it is
    # entered: a called player may be a starter, a named substitute, or just
    # called (role not decided yet).
    lineup = {}
    for tid, key in ((m.home_team_id, "home"), (m.away_team_id, "away")):
        rows = MatchPlayer.query.filter_by(match_id=m.id, team_id=tid).all()
        lineup[key] = {
            "team_id": tid,
            "starters": [label(r.player) for r in rows if r.role == "start"],
            "subs": [label(r.player) for r in rows if r.role == "sub"],
            "called": [label(r.player) for r in rows if r.role == "called"],
        }
    shootout = [{
        "id": k.id, "team_id": k.team_id, "side": _side(m, k.team_id),
        "player": label(k.player),
        "kick_order": k.kick_order, "result": k.result,
        "is_winning_kick": k.is_winning_kick,
    } for k in m.shootout]
    missed_penalties = [{
        "id": p.id, "team_id": p.team_id, "side": _side(m, p.team_id),
        "player": label(p.player), "minute": p.minute, "outcome": p.outcome,
        "keeper": label(p.keeper) or None,
    } for p in sorted(m.missed_penalties, key=lambda x: (x.minute or 999))]
    row = _match_row(m)
    row.update({
        "home_penalty_score": m.home_penalty_score,
        "away_penalty_score": m.away_penalty_score,
        "venue": m.venue_ar or m.venue_en or "",
        "round": m.round_label_ar or m.round_label_en or "",
        # Free-text reason for the result — a team not turning up, no ambulance
        # on site, the ground taken by another match, and so on.
        "note": m.note_ar or m.note_en or "",
        "goals": goals, "cards": cards, "subs": subs, "lineup": lineup,
        "shootout": shootout, "missed_penalties": missed_penalties,
    })
    return row


@entry_bp.get("/api/admin/matches/<int:mid>")
@auth.login_required
def get_match(mid: int):
    m = db.session.get(Match, mid)
    if m is None:
        return jsonify({"error": "المباراة غير موجودة"}), 404
    return jsonify(_match_detail(m))


def _text(v) -> str | None:
    """A typed value as trimmed text, or None when blank. A number sent for a round
    is text too."""
    return ("" if v is None else str(v)).strip() or None


def _as_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _clamp_int(v, lo: int, hi: int):
    """Parse and clamp an int into [lo, hi]; None stays None. Keeps a stray
    negative/huge score or minute from corrupting the standings that these feed."""
    n = _as_int(v)
    if n is None:
        return None
    return max(lo, min(hi, n))


@entry_bp.patch("/api/admin/matches/<int:mid>")
@auth.login_required
def update_match(mid: int):
    m = db.session.get(Match, mid)
    if m is None:
        return jsonify({"error": "المباراة غير موجودة"}), 404
    j = request.get_json(silent=True) or {}

    old_status = m.status  # captured for the auto round-notify transition check
    old_scored = m.home_score is not None and m.away_score is not None
    # A leg of a knockout tie: who fills the later ties before this save, so a
    # changed winner can be moved on (or the save refused) afterwards.
    ko_before = knockout.snapshot(m.stage_id) if m.tie_id else None

    if "status" in j and j["status"] in codes.MATCH_STATUS:
        m.status = j["status"]
    if "home_score" in j:
        m.home_score = _clamp_int(j["home_score"], 0, 99)
    if "away_score" in j:
        m.away_score = _clamp_int(j["away_score"], 0, 99)
    if "home_penalty_score" in j:
        m.home_penalty_score = _clamp_int(j["home_penalty_score"], 0, 99)
    if "away_penalty_score" in j:
        m.away_penalty_score = _clamp_int(j["away_penalty_score"], 0, 99)
    if (m.status == codes.MATCH_STATUS_COMPLETED and m.home_penalty_score is not None
            and m.home_penalty_score == m.away_penalty_score
            and {"status", "home_penalty_score", "away_penalty_score"} & j.keys()):
        db.session.rollback()
        return jsonify({"error": "لا يمكن أن تنتهي ركلات الترجيح بالتعادل"}), 400
    if "week" in j:
        m.week = _text(j["week"])
    if "round" in j:
        r = _text(j["round"])
        m.round_label_ar = r
        m.round_label_en = r
    if "note" in j:
        m.note_ar = (_text(j["note"]) or "")[:255] or None
    if "venue" in j:
        venue = _text(j["venue"])
        # Re-link only when the ground actually changed, so re-saving a match a
        # person linked by hand (a spelling with no exact directory match) keeps it.
        if venue_names.exact_key(venue) != venue_names.exact_key(m.venue_ar or m.venue_en):
            m.venue_id = venue_names.resolve_venue_id(venue)
        m.venue_ar = venue
    if "date" in j:
        date_s = (j.get("date") or "").strip()
        if not date_s:
            # Block clearing the date on a match that already has a result. A match
            # with no date to begin with has nothing to clear, so its result (sent
            # along with the still-empty date) must be accepted.
            if m.match_date is not None and (
                m.home_score is not None or m.away_score is not None
            ):
                return jsonify({"error": "لا يمكن مسح تاريخ مباراة لها نتيجة مسجّلة"}), 400
            m.match_date = None  # cleared → back to TBD
        else:
            # Keep the existing time when only the date is edited; a TBD match
            # being scheduled for the first time defaults to midnight.
            fallback = m.match_date.strftime("%H:%M") if m.match_date else "00:00"
            dt = _parse_dt(date_s, j.get("time") or fallback)
            if dt is None:
                return jsonify({"error": "التاريخ أو الوقت غير صحيح"}), 400
            m.match_date = dt

    # Reassign the stage / group (e.g. a fixture imported under the default
    # stage that really belongs to the knockout, or a group correction). Stage
    # is NOT NULL, so only a real stage in THIS match's competition is accepted
    # — an empty/foreign value leaves it unchanged, never cleared. Moving to a
    # stage that already holds this exact pairing is refused (the same duplicate
    # guard as creation). The group belongs to the (possibly new) stage, so it
    # is validated after the stage is settled; an empty group clears it.
    if "stage_id" in j:
        new_stage = db.session.get(Stage, _as_int(j.get("stage_id"))) if j.get("stage_id") else None
        if (
            new_stage is not None
            and new_stage.competition_id == m.stage.competition_id
            and new_stage.id != m.stage_id
        ):
            if m.tie_id:
                db.session.rollback()
                return jsonify({"error": "هذه مباراة في شجرة الأدوار الإقصائية: لا يمكن نقلها إلى دور آخر"}), 400
            if _live_duplicate(new_stage.id, m.home_team_id, m.away_team_id, m.id):
                return jsonify({"error": "هذه المباراة موجودة بالفعل في هذا الدور"}), 409
            m.stage_id = new_stage.id
            m.group_id = None  # the old group belonged to the old stage
    if "group_id" in j:
        gid = _as_int(j.get("group_id"))
        if gid:
            group = Group.query.filter_by(id=gid, stage_id=m.stage_id).first()
            if group is None:
                return jsonify({"error": "المجموعة لا تنتمي لهذا الدور"}), 400
            m.group_id = group.id
        else:
            m.group_id = None

    # Correcting the two teams (e.g. a fixture entered with the wrong side).
    if ("home_team_id" in j or "away_team_id" in j) and m.tie_id and (
            _as_int(j.get("home_team_id", m.home_team_id)) != m.home_team_id
            or _as_int(j.get("away_team_id", m.away_team_id)) != m.away_team_id):
        # The tree decides who plays here; a team is changed by correcting the
        # earlier result instead.
        db.session.rollback()
        return jsonify({"error": "فريقا هذه المباراة تحددهما شجرة الأدوار الإقصائية"}), 400
    if "home_team_id" in j or "away_team_id" in j:
        # Every event carries a team_id that must be one of the two sides
        # (goals, cards, subs, shootout kicks, line-up rows). Swapping a side
        # out would orphan those, so only allow this while none exist yet.
        has_events = bool(
            m.goals or m.cards or m.substitutions or m.shootout
            or m.missed_penalties
            or MatchPlayer.query.filter_by(match_id=m.id).first()
        )
        if has_events:
            return jsonify({"error": "لا يمكن تغيير الفريقين بعد إدخال الأهداف أو البطاقات أو التبديلات أو التشكيلة — احذفها أولاً أو احذف المباراة وأنشئها من جديد"}), 400
        new_home = _as_int(j.get("home_team_id", m.home_team_id)) or m.home_team_id
        new_away = _as_int(j.get("away_team_id", m.away_team_id)) or m.away_team_id
        if new_home == new_away:
            return jsonify({"error": "اختر فريقين مختلفين"}), 400
        cid = m.stage.competition_id
        enrolled = {
            ct.team_id for ct in CompetitionTeam.query.filter(
                CompetitionTeam.competition_id == cid,
                CompetitionTeam.team_id.in_([new_home, new_away]),
            ).all()
        }
        if new_home not in enrolled or new_away not in enrolled:
            return jsonify({"error": "أحد الفريقين غير مسجَّل في هذه البطولة"}), 400
        # Same guard as creation: no duplicate fixture (same stage, same pair),
        # ignoring this match itself and soft-deleted rows.
        if _live_duplicate(m.stage_id, new_home, new_away, m.id):
            return jsonify({"error": "هذه المباراة موجودة بالفعل في هذا الدور"}), 409
        m.home_team_id = new_home
        m.away_team_id = new_away

    if ko_before is not None:
        db.session.flush()
        error = knockout.check_and_swap(m.stage_id, ko_before)
        if error:
            db.session.rollback()
            return jsonify({"error": error}), 409
    db.session.commit()
    # When this save completes the round, fan out the results digest automatically
    # (in addition to the manual notify-round button). No-op unless it was the
    # last match still awaiting a result.
    _auto_notify_round_if_settled(m, old_status, old_scored)
    return jsonify(_match_detail(m))


@entry_bp.patch("/api/admin/matches/bulk")
@auth.role_required("editor")  # mass edit — beyond a clerk's data-entry scope
def bulk_update_matches():
    """Apply date/time, venue and/or stage+group to several matches at once —
    reschedule a whole round, move a team's fixtures to a new ground, or file an
    imported round under its real stage/group, without opening each match.

    Only these logistics/placement fields; scores/status are left alone (so this
    never triggers the round auto-notify), and the date is only *set*, never
    cleared — a blank field means "leave it". `time` without `date` re-times each
    match on its own day; a TBD match (no date yet) with only a new time is
    skipped. Stage is NOT NULL so it is only ever changed (never cleared); the
    group belongs to that stage — pick a stage, then a group in it, or none to
    clear. A match whose new stage already holds the same pairing is skipped
    (the same duplicate guard as creation), and reported in `skipped`.
    """
    j = request.get_json(silent=True) or {}
    raw_ids = j.get("match_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return jsonify({"error": "اختر مباريات"}), 400
    if len(raw_ids) > 500:
        # Bound the batch: one request must not rewrite an unbounded number of
        # rows in a single transaction.
        return jsonify({"error": "عدد كبير جدًا من المباريات (الحد 500)"}), 400
    ids = list({i for i in (_as_int(x) for x in raw_ids) if i is not None})

    date_s = (j.get("date") or "").strip()
    time_s = (j.get("time") or "").strip()
    # Checked once up front, so a bad value changes nothing at all.
    if (date_s or time_s) and _parse_dt(date_s or "2000-01-01", time_s) is None:
        return jsonify({"error": "التاريخ أو الوقت غير صحيح"}), 400
    has_venue = "venue" in j
    venue = (j.get("venue") or "").strip() or None
    venue_id = venue_names.resolve_venue_id(venue) if has_venue else None

    # Stage/group placement. Both go together against the chosen stage: a group
    # only makes sense inside its stage, so an empty group with a stage set means
    # "no group" (clear). No stage set → placement is left untouched entirely.
    stage_id = _as_int(j.get("stage_id"))
    group_id = _as_int(j.get("group_id"))
    if not (date_s or time_s or has_venue or stage_id is not None):
        return jsonify({"error": "لا توجد تغييرات لتطبيقها"}), 400

    target_stage = None
    target_group = None
    if stage_id is not None:
        target_stage = db.session.get(Stage, stage_id)
        if target_stage is None:
            return jsonify({"error": "الدور غير موجود"}), 400
        if group_id:
            target_group = db.session.get(Group, group_id)
            if target_group is None or target_group.stage_id != target_stage.id:
                return jsonify({"error": "المجموعة لا تنتمي لهذا الدور"}), 400

    matches = Match.query.filter(
        Match.id.in_(ids), Match.deleted_at.is_(None)
    ).all()
    if not matches:
        return jsonify({"error": "لا توجد مباريات"}), 404

    # A stage move must stay inside the same competition — otherwise the matches
    # land in another competition's standings and feed. All selected matches
    # already belong to one competition (the UI scopes selection to it), so this
    # only trips on a malformed request.
    if target_stage is not None and any(
        mm.stage.competition_id != target_stage.competition_id for mm in matches
    ):
        return jsonify({"error": "لا يمكن نقل المباريات إلى دور في بطولة أخرى"}), 400

    group_label = (target_group.name_ar or target_group.name_en) if target_group else None

    updated = 0
    skipped = 0
    for m in matches:
        # Moving to a stage that already holds this exact pairing would duplicate
        # the fixture; skip it (and every other change to it) and report it.
        if target_stage is not None and m.stage_id != target_stage.id:
            if m.tie_id or _live_duplicate(target_stage.id, m.home_team_id, m.away_team_id, m.id):
                # A leg of a knockout tie belongs to its tree's stage.
                skipped += 1
                continue

        changed = False
        if has_venue:
            if venue_names.exact_key(venue) != venue_names.exact_key(m.venue_ar or m.venue_en):
                m.venue_id = venue_id
            m.venue_ar = venue
            changed = True
        if date_s or time_s:
            cur = m.match_date
            d = date_s or (cur.strftime("%Y-%m-%d") if cur else "")
            t = time_s or (cur.strftime("%H:%M") if cur else "00:00")
            if d:  # skip a still-TBD match that got only a new time, no date
                dt = _parse_dt(d, t)
                if dt:
                    m.match_date = dt
                    changed = True
        if target_stage is not None:
            if m.stage_id != target_stage.id:
                m.stage_id = target_stage.id
                changed = True
            new_group_id = target_group.id if target_group else None
            if m.group_id != new_group_id:
                m.group_id = new_group_id
                changed = True
            # Keep the phase label (round) in step with the group, the way
            # creation and single-match edit do — only when a group is set.
            if group_label and m.round_label_ar != group_label:
                m.round_label_ar = group_label
                m.round_label_en = group_label
                changed = True
        if changed:
            updated += 1
    try:
        db.session.commit()
    except Exception:  # noqa: BLE001 - keep the session clean and report cleanly
        db.session.rollback()
        return jsonify({"error": "تعذّر حفظ التغييرات"}), 500
    return jsonify({"updated": updated, "skipped": skipped})


@entry_bp.post("/api/admin/matches/bulk-delete")
@auth.role_required("editor")  # mass delete — beyond a clerk's data-entry scope
def bulk_delete_matches():
    """Soft-delete several matches at once — clear a whole round whose fixtures
    changed, instead of opening and deleting each one by one.

    Same soft-delete as the single endpoint: each still-live match gets its
    deleted_at set, so it drops out of public feeds and standings immediately
    yet can be restored within 24 hours. Already-deleted ids are skipped, not
    an error, so re-running is harmless.
    """
    j = request.get_json(silent=True) or {}
    raw_ids = j.get("match_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return jsonify({"error": "اختر مباريات"}), 400
    if len(raw_ids) > 500:
        # Bound the batch: one request must not soft-delete an unbounded number
        # of rows in a single transaction.
        return jsonify({"error": "عدد كبير جدًا من المباريات (الحد 500)"}), 400
    ids = list({i for i in (_as_int(x) for x in raw_ids) if i is not None})

    matches = Match.query.filter(
        Match.id.in_(ids), Match.deleted_at.is_(None)
    ).all()
    if not matches:
        return jsonify({"error": "لا توجد مباريات"}), 404

    tie_stages = {m.stage_id for m in matches if m.tie_id}
    before = {sid: knockout.snapshot(sid) for sid in tie_stages}
    now = datetime.utcnow()
    for m in matches:
        m.deleted_at = now
    if before:
        db.session.flush()
        for sid, snap in before.items():
            error = knockout.check_and_swap(sid, snap)
            if error:
                db.session.rollback()
                return jsonify({"error": error}), 409
    try:
        db.session.commit()
    except Exception:  # noqa: BLE001 - keep the session clean and report cleanly
        db.session.rollback()
        return jsonify({"error": "تعذّر حذف المباريات"}), 500
    return jsonify({"deleted": len(matches), "deleted_at": now.isoformat()})


@entry_bp.delete("/api/admin/matches/<int:mid>")
@auth.role_required("editor")  # deleting a match is not data entry
def delete_match(mid: int):
    """Soft-delete a match — sets deleted_at so it is hidden from public feeds
    but can be restored within 24 hours.  Standings recalculate on read and so
    correct themselves immediately.
    """
    m = db.session.get(Match, mid)
    if m is None:
        return jsonify({"error": "المباراة غير موجودة"}), 404
    if m.deleted_at is not None:
        return jsonify({"error": "المباراة محذوفة بالفعل"}), 409
    before = knockout.snapshot(m.stage_id) if m.tie_id else None
    m.deleted_at = datetime.utcnow()
    if before is not None:
        db.session.flush()
        error = knockout.check_and_swap(m.stage_id, before)
        if error:
            db.session.rollback()
            return jsonify({"error": error}), 409
    db.session.commit()
    return jsonify({"deleted": mid, "deleted_at": m.deleted_at.isoformat()})


@entry_bp.post("/api/admin/matches/<int:mid>/restore")
@auth.login_required
def restore_match(mid: int):
    """Undo a soft-delete within the 24-hour window."""
    m = db.session.get(Match, mid)
    if m is None:
        return jsonify({"error": "المباراة غير موجودة"}), 404
    if m.deleted_at is None:
        return jsonify({"error": "المباراة غير محذوفة"}), 400
    if datetime.utcnow() - m.deleted_at > timedelta(hours=24):
        return jsonify({"error": "انتهت مهلة الاسترداد (24 ساعة)"}), 400
    # The fixture may have been re-created since; two live copies would both count.
    if _live_duplicate(m.stage_id, m.home_team_id, m.away_team_id, m.id):
        return jsonify({"error": "لا يمكن الاسترداد: أُنشئت هذه المباراة من جديد في نفس الدور. احذف النسخة الجديدة أولًا"}), 409
    before = knockout.snapshot(m.stage_id) if m.tie_id else None
    m.deleted_at = None
    if before is not None:
        db.session.flush()
        error = knockout.check_and_swap(m.stage_id, before)
        if error:
            db.session.rollback()
            return jsonify({"error": error}), 409
    db.session.commit()
    return jsonify(_match_detail(m))


# ── goals & cards ────────────────────────────────────────────────────────────

@entry_bp.post("/api/admin/matches/<int:mid>/goals")
@auth.login_required
def add_goal(mid: int):
    m = db.session.get(Match, mid)
    if m is None:
        return jsonify({"error": "المباراة غير موجودة"}), 404
    j = request.get_json(silent=True) or {}
    team_id = j.get("team_id")
    if team_id not in (m.home_team_id, m.away_team_id):
        return jsonify({"error": "الفريق ليس في هذه المباراة"}), 400
    is_own_goal = bool(j.get("is_own_goal"))
    # team_id is the side the goal counts for. For an own goal the player who
    # put it in belongs to the *other* side, so he has to be looked up there —
    # resolving him against the credited team would not find him and would
    # create a duplicate of him on the wrong club's roster.
    other_id = m.away_team_id if team_id == m.home_team_id else m.home_team_id
    scorer_team = db.session.get(Team, other_id if is_own_goal else team_id)
    scorer = _resolve_player(j.get("scorer", ""), scorer_team)
    if scorer is None:
        return jsonify({"error": "اسم الهدّاف مطلوب"}), 400

    # Nobody assists an own goal.
    assist = None
    if j.get("assist") and not is_own_goal:
        assist = _resolve_player(j.get("assist", ""), db.session.get(Team, team_id))
        if assist and assist.id == scorer.id:
            assist = None

    db.session.add(MatchGoal(
        match_id=m.id, team_id=team_id, scorer_id=scorer.id,
        assist_id=assist.id if assist else None,
        minute=_clamp_int(j.get("minute"), 0, 130),
        is_own_goal=is_own_goal,
        is_penalty=False if is_own_goal else bool(j.get("is_penalty")),
    ))
    db.session.commit()
    return jsonify(_match_detail(m)), 201


@entry_bp.patch("/api/admin/goals/<int:gid>")
@auth.login_required
def update_goal(gid: int):
    g = db.session.get(MatchGoal, gid)
    if g is None:
        return jsonify({"error": "غير موجود"}), 404
    m = db.session.get(Match, g.match_id)
    j = request.get_json(silent=True) or {}

    # The side the goal counts for. Defaults to whatever it already was, so a
    # partial edit (just the minute, say) leaves the scoring team untouched.
    team_id = j.get("team_id", g.team_id)
    if team_id not in (m.home_team_id, m.away_team_id):
        return jsonify({"error": "الفريق ليس في هذه المباراة"}), 400
    is_own_goal = bool(j.get("is_own_goal", g.is_own_goal))

    # Same rule as adding: the player who put an own goal in is on the *other*
    # side, so resolve him there — not against the credited team.
    other_id = m.away_team_id if team_id == m.home_team_id else m.home_team_id
    scorer_team = db.session.get(Team, other_id if is_own_goal else team_id)
    # A key that isn't sent keeps its value; only the players of the side it
    # counted for before can be kept.
    same_side = team_id == g.team_id and is_own_goal == g.is_own_goal
    if "scorer" in j or not same_side:
        scorer = _resolve_player(j.get("scorer", ""), scorer_team)
    else:
        scorer = g.scorer
    if scorer is None:
        return jsonify({"error": "اسم الهدّاف مطلوب"}), 400

    if is_own_goal:
        assist = None  # nobody assists an own goal
    elif "assist" in j:
        assist = _resolve_player(j.get("assist") or "", db.session.get(Team, team_id))
    else:
        assist = g.assist if same_side else None
    if assist and assist.id == scorer.id:
        assist = None

    g.team_id = team_id
    g.scorer_id = scorer.id
    g.assist_id = assist.id if assist else None
    if "minute" in j:
        g.minute = _clamp_int(j["minute"], 0, 130)
    g.is_own_goal = is_own_goal
    g.is_penalty = False if is_own_goal else bool(j.get("is_penalty", g.is_penalty))
    db.session.commit()
    return jsonify(_match_detail(m))


@entry_bp.delete("/api/admin/goals/<int:gid>")
@auth.login_required
def delete_goal(gid: int):
    g = db.session.get(MatchGoal, gid)
    if g is None:
        return jsonify({"error": "غير موجود"}), 404
    mid = g.match_id
    db.session.delete(g)
    db.session.commit()
    return jsonify(_match_detail(db.session.get(Match, mid)))


@entry_bp.post("/api/admin/matches/<int:mid>/cards")
@auth.login_required
def add_card(mid: int):
    m = db.session.get(Match, mid)
    if m is None:
        return jsonify({"error": "المباراة غير موجودة"}), 404
    j = request.get_json(silent=True) or {}
    team_id = j.get("team_id")
    if team_id not in (m.home_team_id, m.away_team_id):
        return jsonify({"error": "الفريق ليس في هذه المباراة"}), 400
    if j.get("card_type") not in codes.CARD_TYPE:
        return jsonify({"error": "نوع البطاقة غير صحيح"}), 400
    team = db.session.get(Team, team_id)
    player = _resolve_player(j.get("player", ""), team)
    if player is None:
        return jsonify({"error": "اسم اللاعب مطلوب"}), 400

    db.session.add(MatchCard(
        match_id=m.id, team_id=team_id, player_id=player.id,
        card_type=j["card_type"], minute=_clamp_int(j.get("minute"), 0, 130),
    ))
    db.session.commit()
    return jsonify(_match_detail(m)), 201


@entry_bp.patch("/api/admin/cards/<int:card_id>")
@auth.login_required
def update_card(card_id: int):
    c = db.session.get(MatchCard, card_id)
    if c is None:
        return jsonify({"error": "غير موجود"}), 404
    m = db.session.get(Match, c.match_id)
    j = request.get_json(silent=True) or {}
    team_id = j.get("team_id", c.team_id)
    if team_id not in (m.home_team_id, m.away_team_id):
        return jsonify({"error": "الفريق ليس في هذه المباراة"}), 400
    card_type = j.get("card_type", c.card_type)
    if card_type not in codes.CARD_TYPE:
        return jsonify({"error": "نوع البطاقة غير صحيح"}), 400
    if "player" in j or team_id != c.team_id:
        player = _resolve_player(j.get("player", ""), db.session.get(Team, team_id))
    else:
        player = c.player
    if player is None:
        return jsonify({"error": "اسم اللاعب مطلوب"}), 400

    c.team_id = team_id
    c.player_id = player.id
    c.card_type = card_type
    if "minute" in j:
        c.minute = _clamp_int(j["minute"], 0, 130)
    db.session.commit()
    return jsonify(_match_detail(m))


@entry_bp.delete("/api/admin/cards/<int:card_id>")
@auth.login_required
def delete_card(card_id: int):
    c = db.session.get(MatchCard, card_id)
    if c is None:
        return jsonify({"error": "غير موجود"}), 404
    mid = c.match_id
    db.session.delete(c)
    db.session.commit()
    return jsonify(_match_detail(db.session.get(Match, mid)))


# ── missed penalties (in play) ───────────────────────────────────────────────
# A scored penalty is a goal with is_penalty; these are the ones that did not go
# in, so a player's penalty record is the two together.


def _missed_pen_fields(m: Match, j: dict, mp: "MatchMissedPenalty | None"):
    """Validate a missed-penalty body against match m. A key left out keeps the
    current value of mp (when editing). Returns (fields, None) or (None, error)."""
    team_id = j.get("team_id", mp.team_id if mp else None)
    if team_id not in (m.home_team_id, m.away_team_id):
        return None, "الفريق ليس في هذه المباراة"
    outcome = j.get("outcome", mp.outcome if mp else "saved")
    if outcome not in codes.MISSED_PENALTY_OUTCOME:
        return None, "طريقة إهدار الضربة غير صحيحة"
    same_side = mp is not None and team_id == mp.team_id
    if "player" in j or not same_side:
        player = _resolve_player(j.get("player", ""), db.session.get(Team, team_id))
    else:
        player = mp.player
    if player is None:
        return None, "اسم اللاعب مطلوب"
    # The keeper is on the other side, and only a saved kick has one.
    keeper = None
    if outcome == "saved":
        if "keeper" in j:
            other_id = m.away_team_id if team_id == m.home_team_id else m.home_team_id
            keeper = _resolve_player(j.get("keeper") or "", db.session.get(Team, other_id))
        elif same_side:
            keeper = mp.keeper
    minute = _clamp_int(j["minute"], 0, 130) if "minute" in j else (mp.minute if mp else None)
    return {"team_id": team_id, "player_id": player.id, "outcome": outcome,
            "keeper_id": keeper.id if keeper else None, "minute": minute}, None


@entry_bp.post("/api/admin/matches/<int:mid>/missed-penalties")
@auth.login_required
def add_missed_penalty(mid: int):
    m = db.session.get(Match, mid)
    if m is None:
        return jsonify({"error": "المباراة غير موجودة"}), 404
    fields, err = _missed_pen_fields(m, request.get_json(silent=True) or {}, None)
    if err:
        return jsonify({"error": err}), 400
    db.session.add(MatchMissedPenalty(match_id=m.id, **fields))
    db.session.commit()
    return jsonify(_match_detail(m)), 201


@entry_bp.patch("/api/admin/missed-penalties/<int:pid>")
@auth.login_required
def update_missed_penalty(pid: int):
    mp = db.session.get(MatchMissedPenalty, pid)
    if mp is None:
        return jsonify({"error": "غير موجود"}), 404
    m = db.session.get(Match, mp.match_id)
    fields, err = _missed_pen_fields(m, request.get_json(silent=True) or {}, mp)
    if err:
        return jsonify({"error": err}), 400
    for k, v in fields.items():
        setattr(mp, k, v)
    db.session.commit()
    return jsonify(_match_detail(m))


@entry_bp.delete("/api/admin/missed-penalties/<int:pid>")
@auth.login_required
def delete_missed_penalty(pid: int):
    mp = db.session.get(MatchMissedPenalty, pid)
    if mp is None:
        return jsonify({"error": "غير موجود"}), 404
    mid = mp.match_id
    db.session.delete(mp)
    db.session.commit()
    return jsonify(_match_detail(db.session.get(Match, mid)))


# ── line-up and substitutions ────────────────────────────────────────────────
# Only who started and who sat on the bench is recorded: MatchPlayer also has
# minutes and positions, but those are laborious to keep by hand and minutes can
# be read back off the substitutions when they are ever wanted.


@entry_bp.put("/api/admin/matches/<int:mid>/lineup")
@auth.login_required
def set_lineup(mid: int):
    """Replace one team's called squad for this match.

    The whole side is sent at once rather than a row at a time: the squad is
    picked as a set, and replacing it wholesale cannot leave a half-saved list
    behind. Every named player is "called up" (a row exists); ``role`` splits them
    into the starting XI (``starters``), named substitutes (``subs``) or players
    called but not yet assigned (``called``). Substitutions are checked afterwards,
    since dropping a player who came on would otherwise leave the sub pointing at
    nobody. ``bench`` is still accepted as an alias for ``subs`` (older clients).
    """
    m = db.session.get(Match, mid)
    if m is None:
        return jsonify({"error": "المباراة غير موجودة"}), 404
    j = request.get_json(silent=True) or {}
    team_id = j.get("team_id")
    if team_id not in (m.home_team_id, m.away_team_id):
        return jsonify({"error": "الفريق ليس في هذه المباراة"}), 400
    team = db.session.get(Team, team_id)

    def resolve_all(names):
        out = []
        for n in names or []:
            p = _resolve_player(str(n), team)
            if p is not None and p.id not in [x.id for x in out]:
                out.append(p)
        return out

    starters = resolve_all(j.get("starters"))
    subs = resolve_all(j.get("subs") if j.get("subs") is not None else j.get("bench"))
    called = resolve_all(j.get("called"))
    # A player named in more than one bucket is a slip; the more specific role
    # wins (start > sub > called).
    starter_ids = {p.id for p in starters}
    subs = [p for p in subs if p.id not in starter_ids]
    assigned_ids = starter_ids | {p.id for p in subs}
    called = [p for p in called if p.id not in assigned_ids]

    keep = assigned_ids | {p.id for p in called}
    stranded = [
        s for s in MatchSubstitution.query.filter_by(match_id=mid, team_id=team_id).all()
        if s.player_in_id not in keep or s.player_out_id not in keep
    ]
    if stranded:
        return jsonify({"error": f"احذف {len(stranded)} تبديلًا يعتمد على لاعب أزلته أولًا"}), 409

    MatchPlayer.query.filter_by(match_id=mid, team_id=team_id).delete()
    for role, group in (("start", starters), ("sub", subs), ("called", called)):
        for p in group:
            db.session.add(MatchPlayer(match_id=mid, team_id=team_id, player_id=p.id,
                                       role=role, is_starter=(role == "start")))
    db.session.commit()
    return jsonify(_match_detail(m))


# Python's date.weekday(): Monday=0 … Sunday=6.
_AR_WEEKDAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


@entry_bp.get("/api/admin/matches/<int:mid>/squad-news")
@auth.role_required("editor")
def squad_news(mid: int):
    """Build a *draft* news item for one team's called squad — it does NOT publish.

    The admin opens this draft in the news editor to add a proper cover photo,
    review it, and submit it themselves (the auto club logo was too low-res to use
    as the cover). Returns the prefilled ``title`` and ``body``.

    Title: «قائمة نادي {الفريق} مواليد {السنة} لمواجهة {المنافس} في الجولة {الجولة}
    {اليوم} الموافق {التاريخ}». Body: the same header line, a blank line, then the
    whole called squad — starters and bench alike — one name per line. The squad
    must be saved first via the line-up endpoint, since that is what this reads.
    """
    m = db.session.get(Match, mid)
    if m is None:
        return jsonify({"error": "المباراة غير موجودة"}), 404
    team_id = request.args.get("team_id", type=int)
    if team_id not in (m.home_team_id, m.away_team_id):
        return jsonify({"error": "الفريق ليس في هذه المباراة"}), 400

    team = db.session.get(Team, team_id)
    opp_id = m.away_team_id if team_id == m.home_team_id else m.home_team_id
    opp = db.session.get(Team, opp_id)
    comp_id = m.stage.competition_id if m.stage else None

    # The whole called squad (starters first, then bench), one name per line.
    rows = (MatchPlayer.query.filter_by(match_id=mid, team_id=team_id)
            .order_by(MatchPlayer.is_starter.desc(), MatchPlayer.id).all())
    names = [n for n in (_pname(r.player) for r in rows) if n]
    if not names:
        return jsonify({"error": "احفظ قائمة الفريق أولًا"}), 400

    # Both names — club with its academy/sponsor alias in brackets — so the
    # caption carries the full identity, matching the fixtures/standings lists.
    team_name = _team_name_inline_ar(team, comp_id)
    opp_name = _team_name_inline_ar(opp, comp_id)
    ag = db.session.get(AgeGroup, team.age_group_id)
    age = (ag.name_ar or ag.name_en or "").strip() if ag else ""
    rnd = (m.week or "").strip()

    parts = [f"قائمة نادي {team_name}".strip()]
    if age:
        parts.append(f"مواليد {age}")
    if opp_name:
        parts.append(f"لمواجهة {opp_name}")
    if rnd:
        parts.append(f"في الجولة {rnd}")
    if m.match_date:
        parts.append(f"{_AR_WEEKDAYS[m.match_date.weekday()]} الموافق {m.match_date.strftime('%Y-%m-%d')}")
    title = " ".join(parts)
    # Header line, a blank line, then the names — so the header reads at the top
    # of the article body too.
    body = title + "\n\n" + "\n".join(names)
    logo = team.club.logo_url if team.club else None

    return jsonify({
        "title": title,
        "body": body,
        "image_url": logo,   # a low-res suggestion only; the admin replaces it
        "date": (m.match_date.date() if m.match_date else today_local()).isoformat(),
        "count": len(names),
    })


@entry_bp.post("/api/admin/matches/<int:mid>/subs")
@auth.login_required
def add_sub(mid: int):
    m = db.session.get(Match, mid)
    if m is None:
        return jsonify({"error": "المباراة غير موجودة"}), 404
    j = request.get_json(silent=True) or {}
    team_id = j.get("team_id")
    if team_id not in (m.home_team_id, m.away_team_id):
        return jsonify({"error": "الفريق ليس في هذه المباراة"}), 400
    team = db.session.get(Team, team_id)

    out_p = _resolve_player(j.get("player_out", ""), team)
    in_p = _resolve_player(j.get("player_in", ""), team)
    if out_p is None or in_p is None:
        return jsonify({"error": "اسم الداخل والخارج مطلوبان"}), 400
    if out_p.id == in_p.id:
        return jsonify({"error": "لا يمكن أن يكون اللاعب داخلًا وخارجًا"}), 400

    named = {mp.player_id: mp.is_starter for mp in
             MatchPlayer.query.filter_by(match_id=mid, team_id=team_id).all()}
    if named:
        # Only checked once a line-up exists, so subs can still be entered for a
        # match whose line-up was never typed in.
        if in_p.id not in named:
            return jsonify({"error": "الداخل ليس ضمن قائمة الفريق"}), 400
        if out_p.id not in named:
            return jsonify({"error": "الخارج ليس ضمن قائمة الفريق"}), 400

    existing = MatchSubstitution.query.filter_by(match_id=mid, team_id=team_id).all()
    if any(s.player_in_id == in_p.id for s in existing):
        return jsonify({"error": "اللاعب دخل بالفعل"}), 409
    if any(s.player_out_id == out_p.id for s in existing):
        return jsonify({"error": "اللاعب خرج بالفعل"}), 409
    # Someone already replaced cannot be taken off again.
    if any(s.player_out_id == in_p.id for s in existing):
        return jsonify({"error": "اللاعب خرج من المباراة"}), 409

    db.session.add(MatchSubstitution(
        match_id=mid, team_id=team_id,
        player_out_id=out_p.id, player_in_id=in_p.id,
        minute=_clamp_int(j.get("minute"), 0, 130),
    ))
    db.session.commit()
    return jsonify(_match_detail(m)), 201


@entry_bp.patch("/api/admin/subs/<int:sid>")
@auth.login_required
def update_sub(sid: int):
    s = db.session.get(MatchSubstitution, sid)
    if s is None:
        return jsonify({"error": "غير موجود"}), 404
    m = db.session.get(Match, s.match_id)
    j = request.get_json(silent=True) or {}
    team_id = j.get("team_id", s.team_id)
    if team_id not in (m.home_team_id, m.away_team_id):
        return jsonify({"error": "الفريق ليس في هذه المباراة"}), 400
    team = db.session.get(Team, team_id)

    out_p = _resolve_player(j.get("player_out", ""), team)
    in_p = _resolve_player(j.get("player_in", ""), team)
    if out_p is None or in_p is None:
        return jsonify({"error": "اسم الداخل والخارج مطلوبان"}), 400
    if out_p.id == in_p.id:
        return jsonify({"error": "لا يمكن أن يكون اللاعب داخلًا وخارجًا"}), 400

    named = {mp.player_id: mp.is_starter for mp in
             MatchPlayer.query.filter_by(match_id=m.id, team_id=team_id).all()}
    if named:
        if in_p.id not in named:
            return jsonify({"error": "الداخل ليس ضمن قائمة الفريق"}), 400
        if out_p.id not in named:
            return jsonify({"error": "الخارج ليس ضمن قائمة الفريق"}), 400

    # Conflicts are checked against the *other* subs, so re-saving this one with
    # the same players it already has is not a clash with itself.
    existing = [x for x in MatchSubstitution.query.filter_by(match_id=m.id, team_id=team_id).all()
                if x.id != s.id]
    if any(x.player_in_id == in_p.id for x in existing):
        return jsonify({"error": "اللاعب دخل بالفعل"}), 409
    if any(x.player_out_id == out_p.id for x in existing):
        return jsonify({"error": "اللاعب خرج بالفعل"}), 409
    if any(x.player_out_id == in_p.id for x in existing):
        return jsonify({"error": "اللاعب خرج من المباراة"}), 409

    s.team_id = team_id
    s.player_out_id = out_p.id
    s.player_in_id = in_p.id
    s.minute = _clamp_int(j.get("minute"), 0, 130)
    db.session.commit()
    return jsonify(_match_detail(m))


@entry_bp.delete("/api/admin/subs/<int:sid>")
@auth.login_required
def delete_sub(sid: int):
    s = db.session.get(MatchSubstitution, sid)
    if s is None:
        return jsonify({"error": "غير موجود"}), 404
    mid = s.match_id
    db.session.delete(s)
    db.session.commit()
    return jsonify(_match_detail(db.session.get(Match, mid)))


# ── penalty shootout ─────────────────────────────────────────────────────────

@entry_bp.post("/api/admin/matches/<int:mid>/shootout")
@auth.login_required
def add_shootout_kick(mid: int):
    m = db.session.get(Match, mid)
    if m is None:
        return jsonify({"error": "المباراة غير موجودة"}), 404
    j = request.get_json(silent=True) or {}
    team_id = j.get("team_id")
    if team_id not in (m.home_team_id, m.away_team_id):
        return jsonify({"error": "الفريق ليس في هذه المباراة"}), 400
    team = db.session.get(Team, team_id)
    player = _resolve_player(j.get("player", ""), team)
    if player is None:
        return jsonify({"error": "اسم اللاعب مطلوب"}), 400
    result = j.get("result", "scored")
    if result not in codes.PENALTY_RESULT:
        result = "scored"
    kick_order = _as_int(j.get("kick_order"))
    if kick_order is None:
        # max+1, not count+1: a deleted kick leaves a gap, so count+1 could land
        # on an order that still exists. This still races two concurrent adds —
        # the loser hits the unique constraint (uq_shootout_kick) and gets a clean
        # 409 below instead of an unhandled 500.
        top = (
            db.session.query(sa.func.max(MatchPenaltyShootout.kick_order))
            .filter_by(match_id=mid, team_id=team_id).scalar()
        )
        kick_order = (top or 0) + 1
    db.session.add(MatchPenaltyShootout(
        match_id=mid, team_id=team_id, player_id=player.id,
        kick_order=kick_order, result=result,
        is_winning_kick=bool(j.get("is_winning_kick", False)),
    ))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "ترتيب الركلة مستخدم بالفعل، أعد المحاولة"}), 409
    return jsonify(_match_detail(m)), 201


@entry_bp.patch("/api/admin/shootout/<int:kid>")
@auth.login_required
def update_shootout_kick(kid: int):
    k = db.session.get(MatchPenaltyShootout, kid)
    if k is None:
        return jsonify({"error": "الركلة غير موجودة"}), 404
    m = k.match
    j = request.get_json(silent=True) or {}
    if "player" in j:
        team = db.session.get(Team, k.team_id)
        player = _resolve_player(j["player"], team)
        if player:
            k.player_id = player.id
    if "result" in j and j["result"] in codes.PENALTY_RESULT:
        k.result = j["result"]
    if "is_winning_kick" in j:
        k.is_winning_kick = bool(j["is_winning_kick"])
    db.session.commit()
    return jsonify(_match_detail(m))


@entry_bp.delete("/api/admin/shootout/<int:kid>")
@auth.login_required
def delete_shootout_kick(kid: int):
    k = db.session.get(MatchPenaltyShootout, kid)
    if k is None:
        return jsonify({"error": "الركلة غير موجودة"}), 404
    mid = k.match_id
    db.session.delete(k)
    db.session.commit()
    return jsonify(_match_detail(db.session.get(Match, mid)))


# ── players ───────────────────────────────────────────────────────────────────

@entry_bp.get("/api/admin/players/search")
@auth.login_required
def search_players():
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify({"players": []})
    pattern = f"%{q}%"
    rows = (
        Player.query
        .filter(sa.or_(Player.full_name_ar.ilike(pattern), Player.full_name_en.ilike(pattern)))
        .order_by(Player.full_name_ar)
        .limit(20)
        .all()
    )

    def player_club(p):
        # Current club (else most recent) — so the merge search shows which club
        # a player is at, not just their name and birth year.
        reg = next((r for r in p.registrations if r.end_date is None), None)
        if reg is None and p.registrations:
            # start_date is nullable=False, but a legacy/imported row can still be
            # null; guard so max() never compares None with a date (matches the
            # public serializer's player_club).
            reg = max(p.registrations, key=lambda r: r.start_date or datetime.min.date())
        club = reg.team.club if reg and reg.team else None
        return (club.name_ar or club.name_en) if club else None

    return jsonify({"players": [
        {"id": p.id, "name": p.full_name_ar or p.full_name_en,
         "birth_year": p.birth_year, "club": player_club(p)}
        for p in rows
    ]})


@entry_bp.get("/api/admin/players/<int:pid>/summary")
@auth.login_required
def player_summary(pid: int):
    """Compact profile for the merge tool — birth year, teams (with age, guest
    and goals), and totals — so an admin can confirm two records are the same
    person before merging them."""
    from app.api import serializers

    p = db.session.get(Player, pid)
    if p is None:
        return jsonify({"error": "غير موجود"}), 404
    full = serializers.player_full(p)
    return jsonify({
        "id": p.id,
        "name": p.full_name_ar or p.full_name_en,
        "birth_year": p.birth_year,
        "goals": full["goals"],
        "assists": full["assists"],
        "appearances": full["appearances"],
        "teams": [{
            "club": c["club"],
            "age": (c["age"] or {}).get("ar") or (c["age"] or {}).get("en") if c["age"] else None,
            "current": c["current"],
            "guest": c.get("is_guest", False),
            "goals": c["goals"],
        } for c in full["career"]],
    })


@entry_bp.post("/api/admin/players/<int:source_id>/merge-into/<int:target_id>")
@auth.role_required("editor")  # merge deletes the source record — irreversible
def merge_players(source_id: int, target_id: int):
    """Re-point every FK that references source onto target, then delete source.

    Used to clean up duplicate player rows created by name-spelling variants in
    the quick-add flow.  Handles the two edge cases:

    - MatchPlayer has a unique (match_id, player_id) constraint: if target is
      already in the same match's lineup, source's row is dropped instead.
    - MatchSubstitution has a check (player_out_id <> player_in_id): if a sub
      would become a self-substitution after re-pointing, it is dropped.
    - PlayerTeam: if target is already registered with the same team, source's
      registration is dropped to avoid a logical duplicate.
    """
    if source_id == target_id:
        return jsonify({"error": "لا يمكن دمج لاعب مع نفسه"}), 400
    source = db.session.get(Player, source_id)
    target = db.session.get(Player, target_id)
    if source is None:
        return jsonify({"error": "اللاعب المصدر غير موجود"}), 404
    if target is None:
        return jsonify({"error": "اللاعب الهدف غير موجود"}), 404

    # Simple FK columns — no unique constraints, bulk UPDATE is safe.
    MatchGoal.query.filter_by(scorer_id=source_id).update(
        {"scorer_id": target_id}, synchronize_session=False)
    MatchGoal.query.filter_by(assist_id=source_id).update(
        {"assist_id": target_id}, synchronize_session=False)
    # A goal where the two merged players were scorer and assister now has
    # scorer_id == assist_id (a player assisting his own goal — forbidden and
    # double-crediting the merged player). Clear the assist in that case.
    MatchGoal.query.filter(
        MatchGoal.scorer_id == target_id,
        MatchGoal.assist_id == target_id,
    ).update({"assist_id": None}, synchronize_session=False)
    MatchCard.query.filter_by(player_id=source_id).update(
        {"player_id": target_id}, synchronize_session=False)
    MatchPenaltyShootout.query.filter_by(player_id=source_id).update(
        {"player_id": target_id}, synchronize_session=False)
    MatchMissedPenalty.query.filter_by(player_id=source_id).update(
        {"player_id": target_id}, synchronize_session=False)
    MatchMissedPenalty.query.filter_by(keeper_id=source_id).update(
        {"keeper_id": target_id}, synchronize_session=False)

    # Substitutions: re-point row by row to catch self-sub violations.
    for sub in MatchSubstitution.query.filter_by(player_out_id=source_id).all():
        if sub.player_in_id == target_id:
            db.session.delete(sub)
        else:
            sub.player_out_id = target_id
    for sub in MatchSubstitution.query.filter_by(player_in_id=source_id).all():
        if sub.player_out_id == target_id:
            db.session.delete(sub)
        else:
            sub.player_in_id = target_id

    # MatchPlayer: unique (match_id, player_id) — drop source if target is already in that lineup.
    target_match_ids = {mp.match_id for mp in MatchPlayer.query.filter_by(player_id=target_id).all()}
    for mp in MatchPlayer.query.filter_by(player_id=source_id).all():
        if mp.match_id in target_match_ids:
            db.session.delete(mp)
        else:
            mp.player_id = target_id

    # PlayerTeam: drop source's registration if target already belongs to the same team.
    target_team_ids = {pt.team_id for pt in PlayerTeam.query.filter_by(player_id=target_id).all()}
    for pt in PlayerTeam.query.filter_by(player_id=source_id).all():
        if pt.team_id in target_team_ids:
            db.session.delete(pt)
        else:
            pt.player_id = target_id

    target_name = target.full_name_ar or target.full_name_en
    db.session.flush()   # apply re-points before the source row is deleted
    db.session.delete(source)
    db.session.commit()
    return jsonify({"merged": source_id, "into": target_id, "target_name": target_name})


@entry_bp.get("/api/admin/players/duplicates")
@auth.login_required
def player_duplicates():
    """Report players whose names collapse to the same key (ignoring hamza / ya /
    ta-marbuta spelling variants) — the usual way quick-add ends up with two rows
    for one person. Each returned group carries enough context (birth year, club,
    appearances, goals) to pick which record to keep, then feeds the merge tool."""
    rows = db.session.query(
        Player.id, Player.full_name_ar, Player.full_name_en, Player.birth_year
    ).all()

    groups: dict[str, list] = {}
    for pid, ar, en, by in rows:
        name = (ar or en or "").strip()
        key = _dup_key(name)
        if len(key) < 3:   # skip blank / single-letter names — noise, not duplicates
            continue
        groups.setdefault(key, []).append((pid, name, by))
    dup = {k: v for k, v in groups.items() if len(v) > 1}

    cand_ids = [pid for members in dup.values() for (pid, _, _) in members]
    if not cand_ids:
        return jsonify({"groups": [], "truncated": False})

    # Appearances and goals per candidate — two grouped queries, not an N+1 walk.
    apps = dict(db.session.query(MatchPlayer.player_id, sa.func.count())
                .filter(MatchPlayer.player_id.in_(cand_ids))
                .group_by(MatchPlayer.player_id).all())
    goals = dict(db.session.query(MatchGoal.scorer_id, sa.func.count())
                 .filter(MatchGoal.scorer_id.in_(cand_ids))
                 .group_by(MatchGoal.scorer_id).all())

    # Current (else most recent) club per candidate, mirroring search_players.
    clubs: dict[int, str | None] = {}
    for p in Player.query.filter(Player.id.in_(cand_ids)).all():
        reg = next((r for r in p.registrations if r.end_date is None), None)
        if reg is None and p.registrations:
            reg = max(p.registrations, key=lambda r: r.start_date or date.min)
        club = reg.team.club if reg and reg.team else None
        clubs[p.id] = (club.name_ar or club.name_en) if club else None

    out = []
    for members in dup.values():
        people = [{
            "id": pid, "name": name, "birth_year": by,
            "club": clubs.get(pid),
            "appearances": int(apps.get(pid, 0)),
            "goals": int(goals.get(pid, 0)),
        } for (pid, name, by) in members]
        # Richest record first — the likely one to keep (the merge target).
        people.sort(key=lambda m: (-m["appearances"], -m["goals"], m["id"]))
        out.append({"players": people})

    # Biggest clusters first; cap so the report stays a page, not a data dump.
    out.sort(key=lambda g: (-len(g["players"]), g["players"][0]["name"]))
    return jsonify({"groups": out[:200], "truncated": len(out) > 200})


# ── coach / club-staff merge (same tool, one person = coach + staff history) ───
@entry_bp.get("/api/admin/coaches/<int:cid>/summary")
@auth.login_required
def coach_summary(cid: int):
    """Compact profile for the coach merge tool — birth year and every post
    (team coaching stints and club youth-sector roles), so an admin can confirm
    two records are the same person before merging them."""
    from app.api import serializers

    c = db.session.get(Coach, cid)
    if c is None:
        return jsonify({"error": "غير موجود"}), 404
    full = serializers.coach_full(c)

    def _one(v):
        return (v or {}).get("ar") or (v or {}).get("en") if v else None

    return jsonify({
        "id": c.id,
        "name": c.full_name_ar or c.full_name_en,
        "birth_year": c.birth_year,
        "roles": [{
            "type": r["type"],                 # "coach" (team) or "manager" (club)
            "club": r["club"],
            "role": _one(r.get("role")),
            "age": _one(r.get("age")),
            "current": r["current"],
        } for r in full["career"]],
    })


@entry_bp.post("/api/admin/coaches/<int:source_id>/merge-into/<int:target_id>")
@auth.role_required("editor")  # merge deletes the source record — irreversible
def merge_coaches(source_id: int, target_id: int):
    """Re-point a person's team-coaching stints and club roles from the duplicate
    (source) record onto the correct (target) one, then delete the source.

    A coach entity is a single person spanning both team stints (TeamCoach) and
    club posts (ClubStaff); merging combines that whole history. Neither table
    has a uniqueness constraint, so re-pointing is safe — an exact-duplicate
    post (same team/club and start date on both records) is dropped rather than
    duplicated.
    """
    if source_id == target_id:
        return jsonify({"error": "لا يمكن دمج مدرّب مع نفسه"}), 400
    source = db.session.get(Coach, source_id)
    target = db.session.get(Coach, target_id)
    if source is None:
        return jsonify({"error": "المدرّب المصدر غير موجود"}), 404
    if target is None:
        return jsonify({"error": "المدرّب الهدف غير موجود"}), 404

    # Team stints: drop an exact duplicate (same team + start date), else re-point.
    target_stints = {(tc.team_id, tc.start_date)
                     for tc in TeamCoach.query.filter_by(coach_id=target_id).all()}
    for tc in TeamCoach.query.filter_by(coach_id=source_id).all():
        if (tc.team_id, tc.start_date) in target_stints:
            db.session.delete(tc)
        else:
            tc.coach_id = target_id

    # Club posts: drop an exact duplicate (same club + start date), else re-point.
    target_posts = {(cs.club_id, cs.start_date)
                    for cs in ClubStaff.query.filter_by(coach_id=target_id).all()}
    for cs in ClubStaff.query.filter_by(coach_id=source_id).all():
        if (cs.club_id, cs.start_date) in target_posts:
            db.session.delete(cs)
        else:
            cs.coach_id = target_id

    target_name = target.full_name_ar or target.full_name_en
    db.session.flush()   # apply re-points before the source row is deleted
    db.session.delete(source)
    db.session.commit()
    return jsonify({"merged": source_id, "into": target_id, "target_name": target_name})


@entry_bp.get("/api/admin/coaches/duplicates")
@auth.login_required
def coach_duplicates():
    """Same idea as player_duplicates, for coach / club-staff entities: group
    records whose names collapse to one key, with the current post and a count of
    posts so an admin can tell the duplicate from the record worth keeping."""
    rows = db.session.query(
        Coach.id, Coach.full_name_ar, Coach.full_name_en, Coach.birth_year
    ).all()

    groups: dict[str, list] = {}
    for cid, ar, en, by in rows:
        name = (ar or en or "").strip()
        key = _dup_key(name)
        if len(key) < 3:
            continue
        groups.setdefault(key, []).append((cid, name, by))
    dup = {k: v for k, v in groups.items() if len(v) > 1}

    cand_ids = [cid for members in dup.values() for (cid, _, _) in members]
    if not cand_ids:
        return jsonify({"groups": [], "truncated": False})

    # Current (else most recent) club + role and a post count per candidate,
    # combining team stints and club roles exactly like search_coaches.
    info: dict[int, tuple] = {}
    for c in Coach.query.filter(Coach.id.in_(cand_ids)).all():
        stints = []
        for tc in c.team_roles:
            club = tc.team.club if tc.team else None
            stints.append((tc.end_date is None, tc.start_date or date.min, club, tc.role_ar or tc.role_en))
        for cs in c.club_roles:
            stints.append((cs.end_date is None, cs.start_date or date.min, cs.club, cs.role_ar or cs.role_en))
        club = role = None
        if stints:
            stints.sort(key=lambda s: (s[0], s[1]), reverse=True)
            _cur, _start, cl, role = stints[0]
            club = (cl.name_ar or cl.name_en) if cl else None
        info[c.id] = (club, role, len(stints))

    out = []
    for members in dup.values():
        people = [{
            "id": cid, "name": name, "birth_year": by,
            "club": info.get(cid, (None, None, 0))[0],
            "role": info.get(cid, (None, None, 0))[1],
            "posts": info.get(cid, (None, None, 0))[2],
        } for (cid, name, by) in members]
        people.sort(key=lambda m: (-m["posts"], m["id"]))
        out.append({"coaches": people})

    out.sort(key=lambda g: (-len(g["coaches"]), g["coaches"][0]["name"]))
    return jsonify({"groups": out[:200], "truncated": len(out) > 200})
