"""Honours: titles, individual awards, and the best XI of a round.

The competition's organizer grants every award; for the stat-based ones (top
scorer / assister) the app suggests the current leader as a one-click shortcut,
but the organizer always confirms. Reads are public — honours show up on player,
team, academy and competition pages.
"""
from collections import defaultdict

from flask import jsonify, request
from sqlalchemy.orm import joinedload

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
    Tla3bnyNews,
    Tla3bnyPlayer,
    Tla3bnyPlayerTeam,
    Tla3bnyTeam,
    Tla3bnyTeamOfRound,
    Tla3bnyTeamOfRoundSlot,
)
from app.models.codes import (
    TLA3BNY_AWARD_TYPE,
    TLA3BNY_COACH_AWARD_TYPES,
    TLA3BNY_MATCH_DONE,
    TLA3BNY_TEAM_AWARD_TYPES,
)
from app.services import tla3bny_auth as auth
from app.services import tla3bny_tables as tables

from . import tla3bny_bp
from .audit import _log
from ._helpers import _err, _forbid, _int, _today_local

_FINISHED = TLA3BNY_MATCH_DONE


# ── helpers ──────────────────────────────────────────────────────────────────
def _admin(comp_id: int) -> bool:
    return auth.is_competition_admin(auth.current_user(), comp_id)


def _lock_competition(competition_id: int) -> None:
    """Serialize award writes within a competition so a double-submit or concurrent
    grant can't slip a duplicate past the replace-then-insert. The singular award
    scopes mix nullable columns (round / match_id), so there's no portable unique
    constraint to lean on — this FOR UPDATE lock is the same approach the caps and the
    point-deduction recompute use (a no-op on SQLite, which has no row locking)."""
    db.session.query(Tla3bnyCompetition.id).filter_by(
        id=competition_id).with_for_update().first()


def _player_row(p: Tla3bnyPlayer | None, count: int | None = None, detail: str | None = None) -> dict:
    if p is None:
        return {}
    cur = p.current_membership()
    team = cur.team if cur else None
    row = {
        "player_id": p.id,
        "player_name": p.name,
        "player_name_en": p.name_en,
        "photo_path": p.photo_path,
        "team_id": team.id if team else None,
        "team_name": team.display_name() if team else None,
    }
    if count is not None:
        row["count"] = count
    if detail is not None:
        row["detail"] = detail
    return row


def _event_counts(comp_id, cage_id=None, round_=None, match_id=None, event_type="goal"):
    """{player_id: count} of an event type over finished matches in scope."""
    mq = db.session.query(Tla3bnyMatch.id).filter(
        Tla3bnyMatch.competition_id == comp_id,
        Tla3bnyMatch.status.in_(_FINISHED),
    )
    if match_id:
        mq = mq.filter(Tla3bnyMatch.id == match_id)
    if cage_id:
        mq = mq.filter(Tla3bnyMatch.competition_age_id == cage_id)
    if round_:
        mq = mq.filter(Tla3bnyMatch.round == round_)
    ids = [r[0] for r in mq.all()]
    counts: dict[int, int] = defaultdict(int)
    if ids:
        for pid, etype, own in db.session.query(
            Tla3bnyMatchEvent.player_id,
            Tla3bnyMatchEvent.event_type,
            Tla3bnyMatchEvent.is_own_goal,
        ).filter(
            Tla3bnyMatchEvent.match_id.in_(ids),
            Tla3bnyMatchEvent.player_id.isnot(None),
            Tla3bnyMatchEvent.event_type == event_type,
        ).all():
            if etype == "goal" and own:
                continue
            counts[pid] += 1
    return counts


def _top_players(counts: dict[int, int], limit: int = 5) -> list[dict]:
    if not counts:
        return []
    top = sorted(counts.items(), key=lambda kv: -kv[1])[:limit]
    players = {
        p.id: p for p in
        Tla3bnyPlayer.query.filter(Tla3bnyPlayer.id.in_([pid for pid, _ in top])).all()
    }
    out = [_player_row(players.get(pid), cnt) for pid, cnt in top]
    return [r for r in out if r]


# ── auto-published news for granted honours ─────────────────────────────────
_AWARD_NEWS = {
    "champion":        ("🏆", "بطل البطولة"),
    "runner_up":       ("🥈", "وصيف البطولة"),
    "third_place":     ("🥉", "صاحب المركز الثالث"),
    "top_scorer":      ("⚽", "هدّاف البطولة"),
    "top_assister":    ("🅰️", "صانع الألعاب"),
    "best_player":     ("⭐", "أفضل لاعب"),
    "best_goalkeeper": ("🧤", "أفضل حارس مرمى"),
    "player_of_round": ("🌟", "لاعب الجولة"),
    "player_of_match": ("🎖️", "رجل المباراة"),
    "best_coach":      ("🎓", "أفضل مدرب"),
    "coach_of_round":  ("📋", "مدرب الجولة"),
}


def _award_recipient(award):
    """(display name, photo) for the winner — a player's profile photo, a coach's
    photo, or a team's own photo (falling back to its academy logo)."""
    if award.team is not None:
        photo = award.team.photo_path or (
            award.team.academy.logo_path if award.team.academy else None)
        return award.team.display_name(), photo
    if award.coach is not None:
        return award.coach.name, award.coach.photo_path
    if award.player is not None:
        return award.player.name, award.player.photo_path
    return "", None


def _announce_award(award):
    """Publish a competition news item for a granted honour, illustrated with the
    winner's photo. Call after the award row is flushed (relationships resolvable)."""
    meta = _AWARD_NEWS.get(award.award_type)
    if meta is None:
        return
    emoji, role = meta
    name, photo = _award_recipient(award)
    if not name:
        return
    # Include the age bracket, not just the competition (display_name is
    # "<sub-comp> · <age>"), so the reader sees which age the honour is in.
    scope = (award.competition_age.display_name if award.competition_age else None) \
        or (award.competition.name if award.competition else "")
    role_full = f"{role} — {award.round}" if award.round else role
    title = f"{emoji} {name} — {role_full}"
    if award.award_type == "player_of_match" and award.match_id:
        mt = Tla3bnyMatch.query.get(award.match_id)
        # The sub-competition (with its age bracket) the match belongs to, so the
        # item reads which bracket the man of the match was picked in.
        sub = award.competition_age.display_name if award.competition_age else None
        if mt and mt.home_team and mt.away_team:
            body = f"{name} رجل مباراة {mt.home_team.display_name()} × {mt.away_team.display_name()}"
        else:
            body = f"{name} رجل المباراة"
        body += f" — {sub}." if sub else "."
    else:
        body = f"حصل {name} على لقب «{role_full}»"
        body += f" في {scope}." if scope else "."
    user = auth.current_user()
    db.session.add(Tla3bnyNews(
        competition_id=award.competition_id,
        competition_age_id=award.competition_age_id,
        award_id=award.id,
        title=title[:255], body=body, image_path=photo,
        news_date=_today_local(), is_published=True,
        author_user_id=user.id if user else None,
    ))


def _delete_award_news(award_ids) -> None:
    """Remove the auto-published announcements for these awards, so re-granting or
    re-publishing an honour replaces its news instead of stacking duplicates."""
    ids = [i for i in award_ids if i]
    if ids:
        Tla3bnyNews.query.filter(Tla3bnyNews.award_id.in_(ids)).delete(
            synchronize_session=False)


def _is_sub_slot(slot: str | None) -> bool:
    """A team-of-the-round bench slot (SUB1..SUB4), as set by the web builder."""
    return bool(slot) and slot.upper().startswith("SUB")


# Arabic position names for the team-of-round news body, which is Arabic prose.
# Positions are stored as canonical codes (ST/CB/…); mirror PLAYER_POSITIONS on
# the web so the body reads "مهاجم: …" instead of "ST: …".
_POSITION_AR = {
    "GK": "حارس مرمى", "RB": "ظهير أيمن", "LB": "ظهير أيسر", "CB": "قلب دفاع",
    "CDM": "وسط مدافع", "CM": "وسط", "CAM": "صانع ألعاب", "RM": "وسط أيمن",
    "LM": "وسط أيسر", "RW": "جناح أيمن", "LW": "جناح أيسر", "ST": "مهاجم",
}


def _position_ar(slot: str | None) -> str:
    """Arabic label for a position slot, stripping its index (CB1 → CB). An
    unknown / legacy free-text slot is returned unchanged."""
    if not slot:
        return ""
    base = "".join(ch for ch in slot if not ch.isdigit()).upper()
    return _POSITION_AR.get(base, slot)


def _announce_team_of_round(totr):
    """Publish a news item for a team-of-the-round best XI, listing every player
    and the team they play for. Substitutes are listed separately on the bench."""
    starters, subs = [], []
    for s in sorted(totr.slots, key=lambda x: x.sort_order):
        p = s.player
        if not p:
            continue
        cur = p.current_membership()
        team_name = cur.team.display_name() if cur and cur.team else "—"
        if _is_sub_slot(s.position_slot):
            subs.append(f"{p.name} ({team_name})")
        else:
            pos = f"{_position_ar(s.position_slot)}: " if s.position_slot else ""
            starters.append(f"{pos}{p.name} ({team_name})")
    if not starters and not subs:
        return
    # Age bracket included (display_name is "<sub-comp> · <age>"), not just name.
    scope = totr.competition_age.display_name if totr.competition_age else ""
    header = f"تشكيلة {totr.round}" + (f" — {scope}" if scope else "")
    body = header + ":\n" + "\n".join(starters)
    if subs:
        body += "\n\nالبدلاء:\n" + "\n".join(subs)
    user = auth.current_user()
    db.session.add(Tla3bnyNews(
        competition_id=totr.competition_id,
        competition_age_id=totr.competition_age_id,
        team_of_round_id=totr.id,
        title=f"👕 {header} — أفضل {len(starters)}"[:255],
        body=body,
        news_date=_today_local(), is_published=True,
        author_user_id=user.id if user else None,
    ))


# ── competition awards: list (public) / grant / revoke (admin) ───────────────
@tla3bny_bp.get("/competitions/<int:comp_id>/awards")
def list_competition_awards(comp_id: int):
    """Every honour in a competition — public (drives the competition Honours tab
    and the player/team profiles)."""
    # Eager-load everything to_dict() touches so N awards cost a few queries, not
    # ~5 each (N+1). All these are many-to-one, so joinedload doesn't multiply rows.
    awards = (
        Tla3bnyAward.query.filter_by(competition_id=comp_id)
        .options(
            joinedload(Tla3bnyAward.player),
            joinedload(Tla3bnyAward.team).joinedload(Tla3bnyTeam.academy),
            joinedload(Tla3bnyAward.coach).joinedload(Tla3bnyCoach.team),
            joinedload(Tla3bnyAward.competition),
            joinedload(Tla3bnyAward.competition_age).joinedload(
                Tla3bnyCompetitionAge.age_category),
            joinedload(Tla3bnyAward.match).joinedload(Tla3bnyMatch.home_team),
            joinedload(Tla3bnyAward.match).joinedload(Tla3bnyMatch.away_team),
        )
        .order_by(Tla3bnyAward.competition_age_id, Tla3bnyAward.award_type)
        .all()
    )
    return jsonify([a.to_dict() for a in awards])


@tla3bny_bp.get("/competitions/<int:comp_id>/coaches")
def competition_coaches(comp_id: int):
    """The coaches of the teams entered in this competition — the pool an organizer
    picks a coach-award (best coach / coach of the round) winner from. Public.
    Optional ``?competition_age_id=`` narrows it to one sub-competition."""
    cage_id = _int(request.args.get("competition_age_id"))
    q = (
        db.session.query(Tla3bnyCoach, Tla3bnyTeam)
        .join(Tla3bnyTeam, Tla3bnyCoach.team_id == Tla3bnyTeam.id)
        .join(Tla3bnyCompetitionTeam, Tla3bnyCompetitionTeam.team_id == Tla3bnyTeam.id)
        .filter(
            Tla3bnyCompetitionTeam.competition_id == comp_id,
            Tla3bnyCompetitionTeam.status != "invited",  # not in the comp yet
            Tla3bnyCoach.end_date.is_(None),  # current staff only
        )
    )
    if cage_id:
        q = q.filter(Tla3bnyCompetitionTeam.competition_age_id == cage_id)
    seen: set[int] = set()
    out = []
    for coach, team in q.order_by(Tla3bnyTeam.id, Tla3bnyCoach.sort_order).all():
        if coach.id in seen:
            continue
        seen.add(coach.id)
        out.append({
            "id": coach.id,
            "name": coach.name,
            "name_en": coach.name_en,
            "photo_path": coach.photo_path,
            "role_ar": coach.role_ar,
            "team_id": team.id,
            "team_name": team.display_name(),
            "team_name_en": team.display_name("en"),
        })
    return jsonify(out)


@tla3bny_bp.post("/competitions/<int:comp_id>/awards")
@auth.login_required
def grant_award(comp_id: int):
    """Grant one honour. Team titles need a team_id; every other type needs a
    player_id. A singular award replaces the previous holder of the same scope:
    per sub-competition for titles/stat/best awards, per match for
    player-of-the-match, per (sub-competition, round) for player-of-the-round."""
    if not _admin(comp_id):
        return _forbid()
    Tla3bnyCompetition.query.get_or_404(comp_id)
    data = request.get_json(silent=True) or {}
    atype = data.get("award_type")
    if atype not in TLA3BNY_AWARD_TYPE:
        return _err("invalid award_type")
    is_team = atype in TLA3BNY_TEAM_AWARD_TYPES
    is_coach = atype in TLA3BNY_COACH_AWARD_TYPES
    player_id = _int(data.get("player_id"))
    team_id = _int(data.get("team_id"))
    coach_id = _int(data.get("coach_id"))
    if is_team and not team_id:
        return _err("team_id is required for a team title")
    if is_coach and not coach_id:
        return _err("coach_id is required for a coach award")
    if not is_team and not is_coach and not player_id:
        return _err("player_id is required for this award")
    cage_id = _int(data.get("competition_age_id"))
    round_ = (data.get("round") or "").strip() or None
    match_id = _int(data.get("match_id"))
    if atype == "player_of_match" and not match_id:
        return _err("match_id is required for player of the match")
    if atype in ("player_of_round", "coach_of_round") and not round_:
        return _err("round is required for a round award")

    # Validate the recipient belongs to this competition. Without this an admin
    # could pin a player award (top scorer, best player, player of the round/
    # match) onto ANY player in the database, and it would surface on that
    # player's public achievements — the same cross-competition pollution
    # enter_result guards against for events. (_approved_in_competition is
    # defined below; resolved at call time.)
    if is_team:
        in_comp = Tla3bnyCompetitionTeam.query.filter_by(
            competition_id=comp_id, team_id=team_id
        ).first()
        if not in_comp:
            return _err("هذا الفريق غير مشارك في البطولة", 409)
    elif is_coach:
        coach = Tla3bnyCoach.query.get_or_404(coach_id)
        # The coach must belong to a team entered in this competition, so a coach
        # award can't be pinned onto an unrelated coach.
        in_comp = Tla3bnyCompetitionTeam.query.filter_by(
            competition_id=comp_id, team_id=coach.team_id
        ).first()
        if not in_comp:
            return _err("هذا المدرب لا يتبع فريقًا مشاركًا في البطولة", 409)
    else:
        Tla3bnyPlayer.query.get_or_404(player_id)
        if not _approved_in_competition(player_id, comp_id):
            return _err("هذا اللاعب غير مسجّل في هذه البطولة", 409)

    # Replace the previous holder of the same singular scope. Lock first so two
    # concurrent grants can't both find "no holder", both insert, and duplicate it.
    _lock_competition(comp_id)
    q = Tla3bnyAward.query.filter_by(competition_id=comp_id, award_type=atype)
    if atype == "player_of_match":
        q = q.filter_by(match_id=match_id)
    elif atype in ("player_of_round", "coach_of_round"):
        q = q.filter_by(competition_age_id=cage_id, round=round_)
    else:
        q = q.filter_by(competition_age_id=cage_id)
    existing = q.all()
    new_player = player_id if not is_team and not is_coach else None
    new_team = team_id if is_team else None
    new_coach = coach_id if is_coach else None
    # Re-granting to the same winner shouldn't publish a duplicate announcement.
    same_winner = any(
        o.player_id == new_player and o.team_id == new_team and o.coach_id == new_coach
        for o in existing
    )
    # Replacing the winner: drop the previous holder's announcement so the feed
    # doesn't keep a stale news next to the new one (same-winner re-grant keeps it).
    if not same_winner:
        _delete_award_news([o.id for o in existing])
    for old in existing:
        db.session.delete(old)

    award = Tla3bnyAward(
        competition_id=comp_id,
        competition_age_id=cage_id,
        award_type=atype,
        round=round_,
        match_id=match_id,
        player_id=new_player,
        team_id=new_team,
        coach_id=new_coach,
        note=(data.get("note") or "").strip() or None,
        created_by_user_id=auth.current_user().id,
    )
    db.session.add(award)
    db.session.flush()
    _log("award_granted", "award", award.id, {
        "award_type": atype, "player_id": award.player_id,
        "team_id": award.team_id, "coach_id": award.coach_id,
    }, competition_id=comp_id)
    if not same_winner:
        _announce_award(award)
    db.session.commit()
    return jsonify(award.to_dict()), 201


@tla3bny_bp.put("/matches/<int:match_id>/player-of-match")
@auth.login_required
def set_player_of_match(match_id: int):
    """Set (or clear) the players of the match. ``player_ids`` is a list of
    player IDs; an empty list clears all. Returns the updated match so the
    card and detail refresh with the new picks."""
    match = Tla3bnyMatch.query.get_or_404(match_id)
    if not auth.can_enter_match_data(auth.current_user(), match.competition_id):
        return _forbid()
    data = request.get_json(silent=True) or {}
    # Accept both the new list form and the legacy single-id form.
    raw_ids = data.get("player_ids")
    if raw_ids is None:
        single = _int(data.get("player_id"))
        player_ids = [single] if single else []
    else:
        player_ids = [x for x in (_int(v) for v in raw_ids) if x]
    # Every pick must be a real participant so an arbitrary player id can't
    # be pinned and appear on that player's public achievements.
    for pid in player_ids:
        if not _approved_in_competition(pid, match.competition_id):
            return _err("أحد اللاعبين غير مسجّل في هذه البطولة", 409)
    # Serialize so a double-submit can't leave duplicate rows.
    _lock_competition(match.competition_id)
    prev_ids = {
        a.player_id for a in Tla3bnyAward.query.filter_by(
            match_id=match_id, award_type="player_of_match"
        ).all()
    }
    Tla3bnyAward.query.filter_by(
        match_id=match_id, award_type="player_of_match"
    ).delete(synchronize_session=False)
    for pid in player_ids:
        award = Tla3bnyAward(
            competition_id=match.competition_id,
            competition_age_id=match.competition_age_id,
            award_type="player_of_match",
            match_id=match_id,
            player_id=pid,
            created_by_user_id=auth.current_user().id,
        )
        db.session.add(award)
        db.session.flush()
        if pid not in prev_ids:
            _announce_award(award)
    db.session.commit()
    return jsonify(match.to_dict(include_events=True))


@tla3bny_bp.delete("/awards/<int:award_id>")
@auth.login_required
def revoke_award(award_id: int):
    award = Tla3bnyAward.query.get_or_404(award_id)
    if not _admin(award.competition_id):
        return _forbid()
    _log("award_revoked", "award", award.id, {"award_type": award.award_type},
         competition_id=award.competition_id)
    # The honour is gone, so its auto-published announcement should go with it.
    _delete_award_news([award.id])
    db.session.delete(award)
    db.session.commit()
    return jsonify({"message": "revoked"})


@tla3bny_bp.post("/awards/<int:award_id>/republish")
@auth.login_required
def republish_award(award_id: int):
    """Re-publish an award's news: drop its previous announcement and generate a
    fresh one from the current data (and the current design). For honours granted
    before a news-format change, or whenever the organizer wants to re-push it."""
    award = Tla3bnyAward.query.get_or_404(award_id)
    if not _admin(award.competition_id):
        return _forbid()
    _delete_award_news([award.id])
    _announce_award(award)
    _log("award_news_republished", "award", award.id,
         {"award_type": award.award_type}, competition_id=award.competition_id)
    db.session.commit()
    return jsonify({"message": "republished"})


# ── suggestions (admin) ──────────────────────────────────────────────────────
@tla3bny_bp.get("/competitions/<int:comp_id>/awards/suggestions")
@auth.login_required
def award_suggestions(comp_id: int):
    """Best-guess winners the organizer can accept with one tap. Empty for the
    purely subjective awards (best player / goalkeeper)."""
    if not _admin(comp_id):
        return _forbid()
    atype = request.args.get("award_type", "")
    cage_id = request.args.get("competition_age_id", type=int)
    round_ = request.args.get("round")
    match_id = request.args.get("match_id", type=int)

    if atype == "top_scorer":
        return jsonify({"players": _top_players(_event_counts(comp_id, cage_id, event_type="goal"))})
    if atype == "top_assister":
        return jsonify({"players": _top_players(_event_counts(comp_id, cage_id, event_type="assist"))})
    if atype == "player_of_round":
        return jsonify({"players": _top_players(_event_counts(comp_id, cage_id, round_=round_, event_type="goal"))})
    if atype == "player_of_match":
        return jsonify({"players": _top_players(_event_counts(comp_id, cage_id, match_id=match_id, event_type="goal"))})
    if atype in TLA3BNY_TEAM_AWARD_TYPES:
        # Standings leaders (works for league stages; knockout is picked by hand).
        age_id = 0
        if cage_id:
            cage = Tla3bnyCompetitionAge.query.get(cage_id)
            age_id = cage.age_category_id if cage else 0
        teams: list[dict] = []
        try:
            groups = tables.standings_by_group(comp_id, age_id, cage_id=cage_id)
        except Exception:  # noqa: BLE001 - a standings hiccup shouldn't 500 the picker
            groups = []
        for g in groups:
            for row in g.get("standings", [])[:3]:
                teams.append({
                    "team_id": row.get("team_id"),
                    "team_name": row.get("team_name"),
                    "detail": f"{row.get('Pts', 0)} نقطة",
                })
        return jsonify({"teams": teams})
    return jsonify({"players": [], "teams": []})


# ── round labels (for the admin pickers) ─────────────────────────────────────
@tla3bny_bp.get("/competitions/<int:comp_id>/rounds")
def competition_rounds(comp_id: int):
    """Distinct round labels used by this competition's matches, for the round
    pickers on player-of-the-round and team-of-the-round."""
    cage_id = request.args.get("competition_age_id", type=int)
    q = db.session.query(Tla3bnyMatch.round).filter(
        Tla3bnyMatch.competition_id == comp_id,
        Tla3bnyMatch.round.isnot(None),
    )
    if cage_id:
        q = q.filter(Tla3bnyMatch.competition_age_id == cage_id)
    return jsonify(sorted({r[0] for r in q.all() if r[0]}))


# ── guests who played in a sub-competition (for the award pickers) ───────────
@tla3bny_bp.get("/competitions/<int:comp_id>/award-guests")
@auth.login_required
def award_guest_players(comp_id: int):
    """Players who appeared for a team in this sub-competition's matches (lineup
    or a match event) without being on any of its rosters: the cross-age guests
    of _lineup_eligible_players (a 2017 player who played a 2015 match).

    The award pickers list the sub-competition's rosters, so a guest could never
    be chosen for an honour in the bracket he actually played in. Each row carries
    the team he played for (not his home team), so the player-of-the-match picker,
    which filters by the match's two teams, finds him too. Only players approved
    somewhere in this competition are returned, matching what grant_award and the
    team-of-the-round save accept."""
    if not _admin(comp_id):
        return _forbid()
    cage_id = request.args.get("competition_age_id", type=int)
    if not cage_id:
        return jsonify([])

    match_ids = [r[0] for r in db.session.query(Tla3bnyMatch.id).filter(
        Tla3bnyMatch.competition_id == comp_id,
        Tla3bnyMatch.competition_age_id == cage_id,
    ).all()]
    if not match_ids:
        return jsonify([])

    # (player, team played for) pairs from lineups and from events.
    pairs: set[tuple[int, int]] = set()
    for pid, tid in db.session.query(Tla3bnyLineupSlot.player_id, Tla3bnyLineup.team_id).join(
        Tla3bnyLineup, Tla3bnyLineupSlot.lineup_id == Tla3bnyLineup.id,
    ).filter(
        Tla3bnyLineup.match_id.in_(match_ids),
        Tla3bnyLineupSlot.player_id.isnot(None),
    ).all():
        pairs.add((pid, tid))
    for pid, tid in db.session.query(Tla3bnyMatchEvent.player_id, Tla3bnyMatchEvent.team_id).filter(
        Tla3bnyMatchEvent.match_id.in_(match_ids),
        Tla3bnyMatchEvent.player_id.isnot(None),
        Tla3bnyMatchEvent.team_id.isnot(None),
    ).all():
        pairs.add((pid, tid))
    if not pairs:
        return jsonify([])

    # Rostered in this sub-competition = already in the pickers' pool.
    rostered = {r[0] for r in db.session.query(Tla3bnyCompetitionPlayer.player_id).join(
        Tla3bnyCompetitionTeam,
        Tla3bnyCompetitionPlayer.competition_team_id == Tla3bnyCompetitionTeam.id,
    ).filter(
        Tla3bnyCompetitionTeam.competition_id == comp_id,
        Tla3bnyCompetitionTeam.competition_age_id == cage_id,
        Tla3bnyCompetitionPlayer.status == "approved",
    ).all()}
    # Approved anywhere in the competition = what the award saves accept.
    approved = {r[0] for r in db.session.query(Tla3bnyCompetitionPlayer.player_id).join(
        Tla3bnyCompetitionTeam,
        Tla3bnyCompetitionPlayer.competition_team_id == Tla3bnyCompetitionTeam.id,
    ).filter(
        Tla3bnyCompetitionTeam.competition_id == comp_id,
        Tla3bnyCompetitionPlayer.status == "approved",
    ).all()}
    guests = sorted(
        (pid, tid) for pid, tid in pairs if pid not in rostered and pid in approved
    )
    if not guests:
        return jsonify([])

    players = {p.id: p for p in Tla3bnyPlayer.query.filter(
        Tla3bnyPlayer.id.in_({pid for pid, _ in guests})).all()}
    teams = {t.id: t for t in Tla3bnyTeam.query.filter(
        Tla3bnyTeam.id.in_({tid for _, tid in guests})).all()}
    out = []
    for pid, tid in guests:
        p, t = players.get(pid), teams.get(tid)
        if p is None:
            continue
        out.append({
            "player_id": p.id,
            "player_name": p.name,
            "player_name_en": p.name_en,
            "photo_path": p.photo_path,
            "team_id": tid,
            "team_name": t.display_name() if t else None,
            "guest": True,
        })
    return jsonify(out)


# ── team of the round (best XI) ──────────────────────────────────────────────
@tla3bny_bp.get("/competitions/<int:comp_id>/team-of-round")
def get_team_of_round(comp_id: int):
    """One round's best XI (pass ``round``), or every round's for a scope."""
    cage_id = request.args.get("competition_age_id", type=int)
    round_ = request.args.get("round")
    q = Tla3bnyTeamOfRound.query.filter_by(competition_id=comp_id)
    if cage_id:
        q = q.filter_by(competition_age_id=cage_id)
    if round_:
        totr = q.filter_by(round=round_).first()
        return jsonify(totr.to_dict() if totr else None)
    return jsonify([t.to_dict() for t in q.order_by(Tla3bnyTeamOfRound.round).all()])


@tla3bny_bp.put("/competitions/<int:comp_id>/team-of-round")
@auth.login_required
def upsert_team_of_round(comp_id: int):
    """Create or replace a round's best XI. Body: round, competition_age_id?,
    formation?, slots:[{player_id, position_slot, sort_order}]."""
    if not _admin(comp_id):
        return _forbid()
    Tla3bnyCompetition.query.get_or_404(comp_id)
    data = request.get_json(silent=True) or {}
    round_ = (data.get("round") or "").strip()
    if not round_:
        return _err("round is required")
    cage_id = _int(data.get("competition_age_id"))
    slots = data.get("slots") or []

    # Every named player must be an approved participant in this competition — else an
    # arbitrary player id could be pinned into a public best XI and surface on that
    # player's achievements (mirrors grant_award / set_player_of_match). Validate
    # before mutating anything.
    slot_pids = [pid for s in slots if (pid := _int(s.get("player_id")))]
    if any(not _approved_in_competition(pid, comp_id) for pid in slot_pids):
        return _err("بعض اللاعبين غير معتمدين في هذه البطولة", 409)

    # Serialize so two concurrent upserts for the same (sub-comp, round) can't both
    # find no existing best XI and create a duplicate.
    _lock_competition(comp_id)
    totr = Tla3bnyTeamOfRound.query.filter_by(
        competition_id=comp_id, competition_age_id=cage_id, round=round_
    ).first()
    was_new = totr is None
    if totr is None:
        totr = Tla3bnyTeamOfRound(
            competition_id=comp_id, competition_age_id=cage_id, round=round_,
            created_by_user_id=auth.current_user().id,
        )
        db.session.add(totr)
    totr.formation = (data.get("formation") or "").strip() or None
    for old in list(totr.slots):
        db.session.delete(old)
    db.session.flush()
    for i, s in enumerate(slots):
        pid = _int(s.get("player_id"))
        if not pid:
            continue
        db.session.add(Tla3bnyTeamOfRoundSlot(
            team_of_round_id=totr.id,
            player_id=pid,
            position_slot=(s.get("position_slot") or "").strip() or None,
            sort_order=_int(s.get("sort_order")) if s.get("sort_order") is not None else i,
        ))
    db.session.flush()
    _log("team_of_round_set", "team_of_round", totr.id, {"round": round_},
         competition_id=comp_id)
    # Announce a newly published best XI (not on every later edit).
    if was_new:
        _announce_team_of_round(totr)
    db.session.commit()
    return jsonify(totr.to_dict())


def _delete_team_of_round_news(totr) -> None:
    """Remove this best XI's announcement(s): the linked one, plus any legacy
    text-only item published before the pitch link existed — matched by the
    auto-generated 👕 title for the same competition + round."""
    Tla3bnyNews.query.filter_by(team_of_round_id=totr.id).delete(
        synchronize_session=False)
    Tla3bnyNews.query.filter(
        Tla3bnyNews.team_of_round_id.is_(None),
        Tla3bnyNews.competition_id == totr.competition_id,
        Tla3bnyNews.title.like(f"👕 تشكيلة {totr.round} —%"),
    ).delete(synchronize_session=False)


@tla3bny_bp.post("/team-of-round/<int:totr_id>/republish")
@auth.login_required
def republish_team_of_round(totr_id: int):
    """Re-publish a best XI's news: drop the old announcement (including a legacy
    text-only one from before the pitch design) and generate a fresh one that
    renders on the pitch. Used after editing the XI, or to upgrade an old item."""
    totr = Tla3bnyTeamOfRound.query.get_or_404(totr_id)
    if not _admin(totr.competition_id):
        return _forbid()
    _delete_team_of_round_news(totr)
    _announce_team_of_round(totr)
    _log("team_of_round_news_republished", "team_of_round", totr.id,
         {"round": totr.round}, competition_id=totr.competition_id)
    db.session.commit()
    return jsonify({"message": "republished"})


@tla3bny_bp.delete("/team-of-round/<int:totr_id>")
@auth.login_required
def delete_team_of_round(totr_id: int):
    totr = Tla3bnyTeamOfRound.query.get_or_404(totr_id)
    if not _admin(totr.competition_id):
        return _forbid()
    # Take its announcement down with it, so the feed doesn't keep a pitch news
    # pointing at a best XI that no longer exists.
    _delete_team_of_round_news(totr)
    db.session.delete(totr)
    db.session.commit()
    return jsonify({"message": "deleted"})


# ── public honours surfaces: player / team / academy ─────────────────────────
def _approved_in_competition(player_id: int, competition_id: int) -> bool:
    return db.session.query(Tla3bnyCompetitionPlayer.id).join(
        Tla3bnyCompetitionTeam,
        Tla3bnyCompetitionPlayer.competition_team_id == Tla3bnyCompetitionTeam.id,
    ).filter(
        Tla3bnyCompetitionTeam.competition_id == competition_id,
        Tla3bnyCompetitionPlayer.player_id == player_id,
        Tla3bnyCompetitionPlayer.status == "approved",
    ).first() is not None


@tla3bny_bp.get("/players/<int:player_id>/achievements")
def player_achievements(player_id: int):
    """A player's honours across competitions: their individual awards, the
    titles their team won while they were in that competition, and the best XIs
    they were picked in."""
    Tla3bnyPlayer.query.get_or_404(player_id)
    individual = (
        Tla3bnyAward.query.filter_by(player_id=player_id)
        .order_by(Tla3bnyAward.competition_id.desc()).all()
    )
    team_ids = {
        m.team_id for m in Tla3bnyPlayerTeam.query.filter_by(player_id=player_id).all()
    }
    titles = []
    if team_ids:
        for a in Tla3bnyAward.query.filter(
            Tla3bnyAward.team_id.in_(team_ids),
            Tla3bnyAward.award_type.in_(TLA3BNY_TEAM_AWARD_TYPES),
        ).all():
            if _approved_in_competition(player_id, a.competition_id):
                titles.append(a)
    totr = []
    for s in Tla3bnyTeamOfRoundSlot.query.filter_by(player_id=player_id).all():
        t = s.team_of_round
        if not t:
            continue
        totr.append({
            "competition_id": t.competition_id,
            "sub_competition_name": t.competition_age.name if t.competition_age else None,
            "round": t.round,
            "position_slot": s.position_slot,
        })
    return jsonify({
        "individual_awards": [a.to_dict() for a in individual],
        "team_titles": [a.to_dict() for a in titles],
        "team_of_round": totr,
    })


@tla3bny_bp.get("/teams/<int:team_id>/honours")
def team_honours(team_id: int):
    """A team's titles, plus the individual awards won by its current squad."""
    Tla3bnyTeam.query.get_or_404(team_id)
    titles = (
        Tla3bnyAward.query.filter(
            Tla3bnyAward.team_id == team_id,
            Tla3bnyAward.award_type.in_(TLA3BNY_TEAM_AWARD_TYPES),
        ).order_by(Tla3bnyAward.competition_id.desc()).all()
    )
    squad_ids = {
        m.player_id for m in
        Tla3bnyPlayerTeam.query.filter_by(team_id=team_id, end_date=None).all()
    }
    player_awards = []
    if squad_ids:
        # Only awards a squad member won *while registered under this team* are
        # this team's honours — a player who won elsewhere before transferring in
        # shouldn't pad this team's trophy list. Individual awards carry no
        # team_id (only titles do), so scope by the competition the player was in
        # this team for: the (player, competition) pairs where the player has an
        # approved registration under this team.
        team_regs = {
            (pid, cid)
            for pid, cid in db.session.query(
                Tla3bnyCompetitionPlayer.player_id,
                Tla3bnyCompetitionTeam.competition_id,
            ).join(
                Tla3bnyCompetitionTeam,
                Tla3bnyCompetitionPlayer.competition_team_id
                == Tla3bnyCompetitionTeam.id,
            ).filter(
                Tla3bnyCompetitionTeam.team_id == team_id,
                Tla3bnyCompetitionPlayer.player_id.in_(squad_ids),
                Tla3bnyCompetitionPlayer.status == "approved",
            ).all()
        }
        if team_regs:
            candidates = Tla3bnyAward.query.filter(
                Tla3bnyAward.player_id.in_(squad_ids)
            ).order_by(Tla3bnyAward.competition_id.desc()).all()
            player_awards = [
                a for a in candidates
                if (a.player_id, a.competition_id) in team_regs
            ]
    return jsonify({
        "titles": [a.to_dict() for a in titles],
        "player_awards": [a.to_dict() for a in player_awards],
    })


@tla3bny_bp.get("/academies/<int:academy_id>/honours")
def academy_honours(academy_id: int):
    """Every title won by any of the academy's teams — the trophy cabinet."""
    team_ids = [t.id for t in Tla3bnyTeam.query.filter_by(academy_id=academy_id).all()]
    if not team_ids:
        return jsonify([])
    titles = (
        Tla3bnyAward.query.filter(
            Tla3bnyAward.team_id.in_(team_ids),
            Tla3bnyAward.award_type.in_(TLA3BNY_TEAM_AWARD_TYPES),
        ).order_by(Tla3bnyAward.competition_id.desc()).all()
    )
    return jsonify([a.to_dict() for a in titles])
