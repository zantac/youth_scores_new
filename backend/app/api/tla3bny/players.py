from collections import defaultdict
from datetime import datetime  # noqa: F401 — kept for type annotations in this file
from io import BytesIO

from flask import Response, jsonify, request
from werkzeug.datastructures import FileStorage
import sqlalchemy as sa
from sqlalchemy import func
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models import (
    missing_required_documents,
    Tla3bnyAcademy,
    Tla3bnyAgeCategory,
    Tla3bnyCompetition,
    Tla3bnyCompetitionAge,
    Tla3bnyCompetitionPlayer,
    Tla3bnyCompetitionTeam,
    Tla3bnyLineup,
    Tla3bnyLineupSlot,
    Tla3bnyMatch,
    Tla3bnyMatchEvent,
    Tla3bnyPlayer,
    Tla3bnyPlayerFile,
    Tla3bnyPlayerTeam,
    Tla3bnyTeam,
)

_FINISHED = ("finished", "completed")
from app.services import storage, upload_gc
from app.services import tla3bny_auth as auth

from . import tla3bny_bp
from .audit import _log
from .matches import _clean_sheet_keepers
from ._helpers import (
    _clip,
    _err,
    _forbid,
    _int,
    _national_id_or_error,
    _normalize_national_id,
    _parse_date,
    _parse_date_or_error,
    _read_payload,
    _save_documents,
    _utcnow,
    save_upload,
)


def _visible_player_files(player: Tla3bnyPlayer):
    """The registration papers this caller may see, or None for no access (the
    public shape, without papers or national ID).

    The owning academy/team login and the super admin see every paper. An
    admin of a competition this player's team plays in sees the player's
    global identity papers plus the ones uploaded for *their* competition, not
    those uploaded for someone else's.

    Team membership, not roster entry, is what grants the organiser access.
    They have to check a player's papers *before* deciding whether to approve
    the entry, and they are often the one adding players to the roster in the
    first place, so gating on an approved entry would lock them out of exactly
    the moment they need it.
    """
    user = auth.current_user()
    if user is None:
        return None
    if user.role == "super_admin":
        return list(player.files)
    team_id = _player_team_id(player)
    if team_id is None:
        return None
    if auth.can_manage_team(user, team_id):
        return list(player.files)
    # An organizer's invitation the academy hasn't accepted grants nothing:
    # otherwise adding any team to your own competition would open its papers.
    comp_ids = (
        db.session.query(Tla3bnyCompetitionTeam.competition_id)
        .filter(
            Tla3bnyCompetitionTeam.team_id == team_id,
            Tla3bnyCompetitionTeam.status != "invited",
        )
        .distinct()
    )
    mine = {cid for (cid,) in comp_ids if auth.is_competition_admin(user, cid)}
    if not mine:
        return None
    # This player's registrations in those competitions; papers tied to any
    # other registration belong to another organizer's competition.
    reg_ids = {
        rid for (rid,) in db.session.query(Tla3bnyCompetitionPlayer.id)
        .join(Tla3bnyCompetitionTeam,
              Tla3bnyCompetitionTeam.id == Tla3bnyCompetitionPlayer.competition_team_id)
        .filter(
            Tla3bnyCompetitionPlayer.player_id == player.id,
            Tla3bnyCompetitionTeam.competition_id.in_(mine),
            Tla3bnyCompetitionTeam.status != "invited",
        )
    }
    return [
        f for f in player.files
        if f.competition_player_id is None or f.competition_player_id in reg_ids
    ]


def _player_dict(player: Tla3bnyPlayer) -> dict:
    """The player in the shape this caller may see (see _visible_player_files)."""
    files = _visible_player_files(player)
    return player.to_dict(with_files=files is not None, files=files)


@tla3bny_bp.get("/players/<int:player_id>")
def get_player(player_id: int):
    """Public profile. The registration papers ride along only for a caller
    allowed to see them (owning academy/team, or a competition admin)."""
    player = Tla3bnyPlayer.query.get_or_404(player_id)
    # A pure orphan — on no team now and never entered in any competition — is
    # unreachable, unowned data (e.g. left behind when its academy was deleted).
    # Hide it from the public profile; a player with a team or any competition
    # history (anti-impostor) stays visible.
    if player.is_orphan():
        return _err("اللاعب غير موجود", 404)
    data = _player_dict(player)
    # Whether THIS viewer may replace/rotate the identity photo. Computed on the
    # same rule as the photo endpoints (any organizer of a competition the player
    # is in), so the control shows for data-entry organizers too — they don't
    # receive the registration list the client would otherwise infer this from.
    data["can_set_photo"] = _organizer_may_set_photo(auth.current_user(), player)
    # Why THIS viewer may not change the player's data or papers (approved in a
    # competition, or past its deadline), or null. Same rule as update_player, so
    # the page can hide upload slots the server would refuse anyway.
    user = auth.current_user()
    data["edit_locked"] = _player_edit_locked(player, user) if user else None
    return jsonify(data)


@tla3bny_bp.get("/player-files/<int:file_id>")
def serve_player_file(file_id: int):
    """Stream a private registration document behind a short-lived signed link.

    No login decorator on purpose: the ``sig`` query param IS the authorisation —
    a signed, ~30-minute token that is only ever minted inside an authorised
    ``with_files=True`` serialization (see ``_visible_player_files``). This lets
    a plain <img>/download tag load the file, which a Bearer-token header cannot,
    while an unauthorised caller never receives a working link.
    """
    if not auth.verify_file_sig(request.args.get("sig", ""), file_id):
        return _err("رابط غير صالح أو منتهي الصلاحية", 403)
    pf = Tla3bnyPlayerFile.query.get_or_404(file_id)
    try:
        data = storage.read_bytes(pf.file_path)
    except (FileNotFoundError, OSError):
        return _err("الملف غير موجود", 404)
    ext = pf.file_path.rsplit(".", 1)[-1] if "." in pf.file_path else ""
    resp = Response(data, mimetype=storage.content_type_for(ext))
    # A private document on a short-lived link: never let a shared/CDN cache keep
    # it, and the signature expires regardless.
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["Content-Disposition"] = "inline"
    return resp


@tla3bny_bp.get("/players/<int:player_id>/registrations")
def player_registrations(player_id: int):
    """Where this player has been entered, and how each request went.

    A registration request is private to the academy/team that made it and to
    the organiser of its competition — it is their paperwork, and the rejection
    reason is what tells *that* academy what to fix and re-upload. Each row is
    authorised on its own entry, so a different academy looking at the same
    child (the two share a national ID, not a team) gets the public profile with
    no registration requests at all — never another academy's approvals.
    """
    player = Tla3bnyPlayer.query.get_or_404(player_id)  # noqa: F841 — existence check
    user = auth.current_user()
    rows = (
        Tla3bnyCompetitionPlayer.query.filter_by(player_id=player_id)
        .join(Tla3bnyCompetitionPlayer.entry)
        .join(Tla3bnyCompetitionTeam.competition)
        .order_by(Tla3bnyCompetition.name.asc())
        .all()
    )
    out = []
    for cp in rows:
        entry = cp.entry
        comp = entry.competition if entry else None
        # Scope to this entry: only the owning academy/team login or the
        # competition's organiser may see that this request exists at all.
        if not (
            entry
            and user
            and (
                auth.can_manage_team(user, entry.team_id)
                or auth.is_competition_admin(user, entry.competition_id)
            )
        ):
            continue
        # Papers are per registration: this entry's own sub-competition's set,
        # matched against the papers uploaded for *this* entry. Fall back to an
        # age match only for legacy rows without a competition_age_id (matching by
        # age alone picks the wrong sub-competition when two share an age).
        cage = None
        if comp:
            cage = entry.competition_age or next(
                (a for a in comp.ages
                 if a.age_category_id == entry.age_category_id),
                None,
            )
        required = cage.documents if cage else (comp.documents if comp else [])
        out.append({
            "id": cp.id,
            "competition_id": comp.id if comp else None,
            "competition_name": comp.name if comp else None,
            "status": cp.status,
            "rejection_reason": cp.rejection_reason,
            "required_documents": required,
            "missing_documents": missing_required_documents(
                required, (f.label for f in cp.effective_files)),
        })
    return jsonify(out)


@tla3bny_bp.get("/players/<int:player_id>/stats")
def player_stats(player_id: int):
    """Career statistics for one player, broken down by competition.

    Counts goals, assists, yellow cards, red cards, and appearances (lineup
    slots in finished matches) across every competition the player has events
    or lineup entries in.  Public endpoint — no auth required.
    """
    Tla3bnyPlayer.query.get_or_404(player_id)

    # ── event stats (goals / assists / cards) ────────────────────────────────
    event_rows = (
        db.session.query(
            Tla3bnyMatch.competition_id,
            Tla3bnyMatchEvent.event_type,
            func.count().label("cnt"),
        )
        .join(Tla3bnyMatch, Tla3bnyMatchEvent.match_id == Tla3bnyMatch.id)
        .filter(
            Tla3bnyMatchEvent.player_id == player_id,
            Tla3bnyMatch.status.in_(_FINISHED),
            Tla3bnyMatchEvent.event_type.in_(["goal", "assist", "yellow", "second_yellow", "red"]),
            # Own goals are not credited to the scorer, matching youthscores.
            sa.or_(
                Tla3bnyMatchEvent.event_type != "goal",
                Tla3bnyMatchEvent.is_own_goal == False,  # noqa: E712
            ),
        )
        .group_by(Tla3bnyMatch.competition_id, Tla3bnyMatchEvent.event_type)
        .all()
    )

    # ── appearances (lineup slots in finished matches) ────────────────────────
    appearance_rows = (
        db.session.query(
            Tla3bnyMatch.competition_id,
            func.count(func.distinct(Tla3bnyMatch.id)).label("cnt"),
        )
        .join(Tla3bnyLineup, Tla3bnyLineup.match_id == Tla3bnyMatch.id)
        .join(Tla3bnyLineupSlot, Tla3bnyLineupSlot.lineup_id == Tla3bnyLineup.id)
        .filter(
            Tla3bnyLineupSlot.player_id == player_id,
            Tla3bnyMatch.status.in_(_FINISHED),
        )
        .group_by(Tla3bnyMatch.competition_id)
        .all()
    )

    # Aggregate into {comp_id: {stat: count}}.
    per_comp: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for comp_id, etype, cnt in event_rows:
        key = {"goal": "goals", "assist": "assists", "yellow": "yellow_cards", "second_yellow": "red_cards", "red": "red_cards"}[etype]
        per_comp[comp_id][key] += cnt
    for comp_id, cnt in appearance_rows:
        per_comp[comp_id]["appearances"] += cnt

    # Clean sheets: finished matches where he kept goal (started in the GK
    # slot, or came on for the keeper) and his team conceded nothing — the same
    # rule as the /analysis board. Any lineup slot makes a match a candidate;
    # _clean_sheet_keepers decides who kept goal.
    gk_match_ids = [
        mid for (mid,) in db.session.query(Tla3bnyLineup.match_id)
        .join(Tla3bnyLineupSlot, Tla3bnyLineupSlot.lineup_id == Tla3bnyLineup.id)
        .filter(Tla3bnyLineupSlot.player_id == player_id)
        .distinct()
    ]
    if gk_match_ids:
        gk_matches = Tla3bnyMatch.query.filter(Tla3bnyMatch.id.in_(gk_match_ids)).all()
        for m, _tid, pid in _clean_sheet_keepers(gk_matches):
            if pid == player_id:
                per_comp[m.competition_id]["clean_sheets"] += 1

    # Fetch competition names in one query.
    comp_ids = list(per_comp)
    comp_map: dict[int, Tla3bnyCompetition] = {}
    if comp_ids:
        for c in (
            Tla3bnyCompetition.query
            .options(selectinload(Tla3bnyCompetition.season))
            .filter(Tla3bnyCompetition.id.in_(comp_ids))
            .all()
        ):
            comp_map[c.id] = c

    _zero = {"goals": 0, "assists": 0, "yellow_cards": 0, "red_cards": 0, "appearances": 0,
             "clean_sheets": 0}

    by_competition = []
    for comp_id, stats in per_comp.items():
        comp = comp_map.get(comp_id)
        row = {**_zero, **stats}
        row["competition_id"] = comp_id
        row["competition_name"] = comp.name if comp else None
        row["season_name"] = (
            (comp.season.name_ar or comp.season.name) if comp and comp.season else None
        )
        by_competition.append(row)

    by_competition.sort(key=lambda x: (x["competition_name"] or ""))

    totals = {k: sum(c[k] for c in by_competition) for k in _zero}

    # Career penalties in play (shootout kicks are left out): scored ones are
    # goals flagged is_penalty, the rest missed_penalty events. `saved` counts
    # the ones he kept out as keeper.
    def _pen_count(*conds) -> int:
        return (db.session.query(func.count(Tla3bnyMatchEvent.id))
                .join(Tla3bnyMatch, Tla3bnyMatchEvent.match_id == Tla3bnyMatch.id)
                .filter(Tla3bnyMatch.status.in_(_FINISHED), *conds).scalar() or 0)

    penalties = {
        "scored": _pen_count(Tla3bnyMatchEvent.player_id == player_id,
                             Tla3bnyMatchEvent.event_type == "goal",
                             Tla3bnyMatchEvent.is_penalty.is_(True),
                             Tla3bnyMatchEvent.is_own_goal.is_(False)),
        "missed": _pen_count(Tla3bnyMatchEvent.player_id == player_id,
                             Tla3bnyMatchEvent.event_type == "missed_penalty"),
        "saved": _pen_count(Tla3bnyMatchEvent.keeper_id == player_id,
                            Tla3bnyMatchEvent.event_type == "missed_penalty"),
    }

    return jsonify({
        "player_id": player_id,
        "totals": totals,
        "by_competition": by_competition,
        "penalties": penalties,
    })


@tla3bny_bp.post("/teams/<int:team_id>/players")
@auth.login_required
def create_player(team_id: int):
    """Add a player to the team's squad — the academy's durable global roster.

    This only builds the squad; it does *not* enter the player in any
    competition. Entering players in a competition — with that competition's own
    required papers — is a separate step the academy does per competition:
    ``POST /competition-teams/<entry_id>/players``. Keeping the two apart is what
    lets a team play a new competition (or the same one next season) and submit a
    fresh document set for it without touching last season's registration.
    """
    if not auth.can_manage_team(auth.current_user(), team_id):
        return _forbid()
    team = Tla3bnyTeam.query.get_or_404(team_id)
    # Squad building is gated on approval, same as coaching staff: the team must
    # be entered in (and approved for) at least one competition before players
    # can be added. Mirrors the frontend gate and keeps the two endpoints
    # consistent.
    if not Tla3bnyCompetitionTeam.query.filter_by(team_id=team_id, status="active").first():
        return _err(
            "الفريق لم يُضَف لأي بطولة بعد — تواصل مع المنظّم لإضافته أولًا", 403
        )

    data, files = _read_payload()
    name = (data.get("name") or "").strip()
    if not name:
        return _err("name is required")
    if len(name) > 200:
        return _err("اسم اللاعب طويل جدًا (الحد الأقصى 200 حرف)")
    dob, dob_err = _parse_date_or_error(data.get("dob"))
    if dob_err:
        return _err(dob_err, 400)
    # Date of birth is required, and the player must not be OLDER than the team's
    # age bracket: a team for birth-year Y (oldest_birth_year) can only take players
    # born in Y or later. Younger players are allowed (they may guest up). Mirrors
    # the over-age check the lineup uses.
    if dob is None:
        return _err("تاريخ ميلاد اللاعب مطلوب", 400)
    oldest = team.age_category.oldest_birth_year if team.age_category else None
    if oldest is not None and dob.year < oldest:
        return _err(
            f"عمر اللاعب أكبر من فئة الفريق — يجب أن يكون من مواليد {oldest} أو أحدث", 400
        )

    # A player photo is mandatory — it is used to verify the player's identity.
    if files is None or not files.get("photo"):
        return _err("صورة اللاعب مطلوبة", 400)

    # National ID is mandatory the moment a player joins a squad — it is the
    # identity key the anti-duplicate rule matches on, so a missing one would be a
    # hole in it. Validate the format, then reject a national ID already used by a
    # player in this same academy (the same person can't be entered twice).
    national_id, nid_err = _national_id_or_error(data.get("national_id"))
    if nid_err:
        return _err(nid_err, 400)
    if not national_id:
        return _err("الرقم القومي مطلوب لإضافة اللاعب", 400)
    dup = _national_id_in_academy(national_id, team.academy_id)
    if dup is not None:
        return _err(
            f"لاعب بنفس الرقم القومي مسجّل بالفعل في هذه الأكاديمية ({dup.name})", 409
        )

    photo = None
    try:
        if files is not None and files.get("photo"):
            photo = save_upload(files.get("photo"), kind="image")
    except ValueError as e:
        return _err(str(e))

    # Re-check the per-academy duplicate under a lock right before inserting.
    # national_id has no DB unique constraint (it's academy-scoped via memberships),
    # so without this a concurrent create with the same ID could pass the check
    # above and insert a second impostor row. Locking the academy row serializes
    # creates for this academy; the photo upload already happened, so the lock is
    # held only for the fast re-check + insert.
    db.session.query(Tla3bnyAcademy.id).filter_by(
        id=team.academy_id).with_for_update().first()
    dup = _national_id_in_academy(national_id, team.academy_id)
    if dup is not None:
        return _err(
            f"لاعب بنفس الرقم القومي مسجّل بالفعل في هذه الأكاديمية ({dup.name})", 409
        )

    player = Tla3bnyPlayer(
        name=name,
        name_en=_clip(data.get("name_en"), 255),
        dob=dob,
        national_id=national_id,
        position=_clip(data.get("position"), 50),
        sub_position=_clip(data.get("sub_position"), 50),
        photo_path=photo,
    )
    db.session.add(player)
    db.session.flush()

    db.session.add(
        Tla3bnyPlayerTeam(
            player_id=player.id,
            team_id=team_id,
            jersey_number=_int(data.get("jersey_number")),
            start_date=_parse_date(data.get("start_date")) or _utcnow().date(),
            status="active",
        )
    )
    db.session.commit()
    return jsonify(player.to_dict(with_files=True)), 201


@tla3bny_bp.get("/competition-teams/<int:entry_id>/registration")
@auth.login_required
def competition_registration(entry_id: int):
    """The per-competition registration screen for the academy: every squad
    player, whether they are entered in *this* competition, and the papers this
    competition requires for each of them (its own set, not the global one)."""
    entry = Tla3bnyCompetitionTeam.query.get_or_404(entry_id)
    if not auth.can_manage_team(auth.current_user(), entry.team_id):
        return _forbid()
    comp = entry.competition
    cage = entry.competition_age or Tla3bnyCompetitionAge.query.filter_by(
        competition_id=entry.competition_id,
        age_category_id=entry.age_category_id,
    ).first()
    required = cage.documents if cage else (comp.documents if comp else [])

    # Registrations for this entry, keyed by player.
    regs = {
        cp.player_id: cp
        for cp in Tla3bnyCompetitionPlayer.query.filter_by(
            competition_team_id=entry.id
        ).all()
    }
    active_count = sum(
        1 for cp in regs.values() if cp.status in ("pending", "approved")
    )

    players = []
    for mem in Tla3bnyPlayerTeam.query.filter_by(
        team_id=entry.team_id, end_date=None, status="active"
    ).all():
        p = mem.player
        if p is None:
            continue
        cp = regs.get(mem.player_id)
        # This registration's papers (if any) plus the player's global identity
        # papers — either satisfies a required document.
        files = list(cp.effective_files) if cp else [
            f for f in p.files if f.competition_player_id is None
        ]
        players.append({
            "player_id": p.id,
            "player_name": p.name,
            "player_name_en": p.name_en,
            "photo_path": p.photo_path,
            "position": p.position,
            "dob": p.dob.isoformat() if p.dob else None,
            "jersey_number": mem.jersey_number,
            "competition_player_id": cp.id if cp else None,
            "registration_status": cp.status if cp else None,
            "rejection_reason": cp.rejection_reason if cp else None,
            "files": [f.to_dict() for f in files],
            "missing_documents": missing_required_documents(
                required, (f.label for f in files)),
        })

    admin = auth.is_competition_admin(auth.current_user(), entry.competition_id)
    return jsonify({
        "entry_id": entry.id,
        "competition_id": entry.competition_id,
        "competition_name": comp.name if comp else None,
        "sub_competition_name": cage.name if cage else None,
        "status": entry.status,
        "required_documents": required,
        "max_players": cage.max_players_per_team if cage else None,
        "registered_count": active_count,
        "registration_open": bool(comp and comp.registration_open) and (
            admin or not (cage and cage.registration_deadline_passed)
        ),
        "replacements_open": cage.replacements_open if cage else False,
        "players": players,
    })


@tla3bny_bp.post("/competition-players/<int:cp_id>/documents")
@auth.login_required
def upload_registration_documents(cp_id: int):
    """Upload / refresh the papers for one competition registration.

    Papers are per competition, so they attach to this ``Tla3bnyCompetitionPlayer``
    entry — not the player globally — and never touch another competition's set.
    Refreshing the papers of an already-reviewed registration re-opens it: an
    approved or rejected entry goes back to the organiser as pending.
    """
    cp = Tla3bnyCompetitionPlayer.query.get_or_404(cp_id)
    entry = cp.entry
    if not auth.can_manage_team(auth.current_user(), entry.team_id):
        return _forbid()
    player = cp.player
    if player is None:
        return _err("player not found", 404)
    is_admin = auth.is_competition_admin(auth.current_user(), entry.competition_id)
    # Once this registration is approved, its papers are frozen for the academy:
    # swapping the evidence behind an approved player is the same fraud as swapping
    # the photo. Only the competition's admin (or super admin) may change them —
    # doing so re-opens the review below.
    if cp.status == "approved" and not is_admin:
        return _err("لا يمكن تعديل أوراق لاعب تم اعتماده — تواصل مع إدارة البطولة", 403)
    # Frozen once the deadline passes, except for the competition's own admins.
    cage = entry.competition_age or Tla3bnyCompetitionAge.query.filter_by(
        competition_id=entry.competition_id, age_category_id=entry.age_category_id
    ).first()
    if cage and cage.registration_deadline_passed and not is_admin:
        return _err("انتهى موعد تسجيل اللاعبين في هذه البطولة", 403)

    data, files = _read_payload()
    try:
        _save_documents(player, data, files, competition_player=cp)
    except ValueError as e:
        return _err(str(e))

    # A paper refresh re-opens the review.
    if cp.status in ("approved", "rejected"):
        cp.status = "pending"
        cp.rejection_reason = None
    db.session.commit()
    return jsonify(cp.to_dict(with_files=True))


@tla3bny_bp.post("/competition-players/<int:cp_id>/replace")
@auth.login_required
def replace_competition_player(cp_id: int):
    """Mark an approved competition player as replaced during the replacement window.

    The player stays on the team and retains all their match history; they are
    simply removed from this competition's active roster so a new player can
    take their slot.
    """
    cp = Tla3bnyCompetitionPlayer.query.get_or_404(cp_id)
    entry = cp.entry
    if not auth.can_manage_team(auth.current_user(), entry.team_id):
        return _forbid()
    if cp.status != "approved":
        return _err("Only approved players can be replaced")
    cage = entry.competition_age or Tla3bnyCompetitionAge.query.filter_by(
        competition_id=entry.competition_id,
        age_category_id=entry.age_category_id,
    ).first()
    if not cage or not cage.replacements_open:
        return _err("Replacement window is not open for this sub-competition")
    comp = entry.competition
    if comp and comp.status == "finished":
        return _err("لا يمكن الاستبدال في بطولة منتهية", 409)
    # Lock the parent entry row so concurrent replaces serialize. (A
    # `.with_for_update().count()` locks nothing — an aggregate FOR UPDATE is a
    # no-op and errors on Postgres — so lock the entry like the roster-add cap check
    # does, then count plainly.)
    db.session.query(Tla3bnyCompetitionTeam.id).filter_by(
        id=entry.id
    ).with_for_update().first()
    replaced_count = Tla3bnyCompetitionPlayer.query.filter_by(
        competition_team_id=entry.id, status="replaced"
    ).count()
    if replaced_count >= cage.max_replacements:
        return _err(
            f"تم استنفاد حصة الاستبدال ({cage.max_replacements} لاعبين)", 409
        )
    cp.status = "replaced"
    _log("player_replaced", "competition_player", cp.id, {
        "player_id": cp.player_id,
        "player_name": cp.player.name if cp.player else None,
        "team_id": entry.team_id,
        "competition_id": entry.competition_id,
    }, competition_id=entry.competition_id)
    db.session.commit()
    return jsonify(cp.to_dict())


def _player_team_id(player: Tla3bnyPlayer) -> int | None:
    cur = player.current_membership()
    return cur.team_id if cur else None


def _national_id_in_academy(
    national_id: str, academy_id: int, exclude_player_id: int | None = None
) -> Tla3bnyPlayer | None:
    """The player (if any) in ``academy_id`` who already holds this national ID,
    via an open membership on one of the academy's teams. Used to keep the same
    person from being entered twice in one academy. Returns None when free."""
    q = (
        db.session.query(Tla3bnyPlayer)
        .join(Tla3bnyPlayerTeam, Tla3bnyPlayerTeam.player_id == Tla3bnyPlayer.id)
        .join(Tla3bnyTeam, Tla3bnyTeam.id == Tla3bnyPlayerTeam.team_id)
        .filter(
            Tla3bnyPlayer.national_id == national_id,
            Tla3bnyTeam.academy_id == academy_id,
            Tla3bnyPlayerTeam.end_date.is_(None),
        )
    )
    if exclude_player_id is not None:
        q = q.filter(Tla3bnyPlayer.id != exclude_player_id)
    return q.first()


def _national_id_clash_in_competition(
    player: Tla3bnyPlayer, competition_id: int
) -> "Tla3bnyCompetitionPlayer | None":
    """An active (pending/approved) roster entry, on any team in ``competition_id``,
    for a *different* player row that shares this player's national ID — i.e. the
    same real child already entered in this competition by another academy (or
    this academy's other team). Returns the clashing entry, or None when clear.
    A player with no national ID can't be matched, so it returns None (the caller
    requires the ID before this runs)."""
    if not player.national_id:
        return None
    return (
        db.session.query(Tla3bnyCompetitionPlayer)
        .join(
            Tla3bnyCompetitionTeam,
            Tla3bnyCompetitionPlayer.competition_team_id == Tla3bnyCompetitionTeam.id,
        )
        .join(Tla3bnyPlayer, Tla3bnyCompetitionPlayer.player_id == Tla3bnyPlayer.id)
        .filter(
            Tla3bnyCompetitionTeam.competition_id == competition_id,
            Tla3bnyPlayer.national_id == player.national_id,
            Tla3bnyCompetitionPlayer.player_id != player.id,
            Tla3bnyCompetitionPlayer.status.in_(("pending", "approved")),
        )
        .first()
    )


def _player_edit_locked(player: Tla3bnyPlayer, user,
                        include_reg_closed: bool = False) -> str | None:
    """Changing a player's global data (name, photo, DOB, papers…) is frozen for
    the academy; only the relevant competition's admin (or the super admin, who
    counts as admin everywhere) may still edit. Returns a message if the caller
    is locked out.

      1. The player has been APPROVED in a competition (cp.status == "approved"),
         or was ever approved (approved_by_user_id is not None) — re-uploading
         papers resets cp.status to "pending" but must not re-open the identity
         freeze, otherwise an academy could swap a player's data without going
         through the replacement flow.
      2. A competition's player-registration deadline has passed — frozen for the
         academy even while the registration is still only pending.
      3. (include_reg_closed=True only) The competition's registration is manually
         closed (registration_open=False). Used for paper *deletion* but not for
         profile edits: an academy admin may still fix a typo on a pending player
         even when registration is closed, they just can't delete papers.
    """
    regs = Tla3bnyCompetitionPlayer.query.filter(
        Tla3bnyCompetitionPlayer.player_id == player.id,
        Tla3bnyCompetitionPlayer.status.in_(("pending", "approved")),
    ).all()
    for cp in regs:
        entry = cp.entry
        if entry is None:
            continue
        comp = entry.competition
        # Once a competition is finished the freeze lifts: the academy may edit
        # the player's profile to prepare them for a new registration.
        if comp and comp.status == "finished":
            continue
        if auth.is_competition_admin(user, entry.competition_id):
            continue  # that competition's admin (and the super admin) may edit
        if cp.status == "approved" or cp.approved_by_user_id is not None:
            return "لا يمكن تعديل بيانات لاعب تم اعتماده في بطولة — تواصل مع إدارة البطولة"
        cage = entry.competition_age or Tla3bnyCompetitionAge.query.filter_by(
            competition_id=entry.competition_id,
            age_category_id=entry.age_category_id,
        ).first()
        if cage and cage.registration_deadline_passed:
            return "انتهى موعد تعديل بيانات اللاعبين في هذه البطولة"
        if include_reg_closed:
            if comp and not comp.registration_open:
                return "تسجيل اللاعبين مغلق في هذه البطولة"
    return None


@tla3bny_bp.put("/players/<int:player_id>")
@auth.login_required
def update_player(player_id: int):
    player = Tla3bnyPlayer.query.get_or_404(player_id)
    team_id = _player_team_id(player)
    if team_id is None or not auth.can_manage_team(auth.current_user(), team_id):
        return _forbid()
    locked = _player_edit_locked(player, auth.current_user())
    if locked:
        return _err(locked, 403)
    data, files = _read_payload()

    if data.get("name"):
        new_name = data.get("name").strip()
        if len(new_name) > 200:
            return _err("اسم اللاعب طويل جدًا (الحد الأقصى 200 حرف)")
        player.name = new_name
    if "name_en" in data:
        player.name_en = _clip(data.get("name_en"), 255)
    if "dob" in data:
        dob, dob_err = _parse_date_or_error(data.get("dob"))
        if dob_err:
            return _err(dob_err, 400)
        player.dob = dob
    if _normalize_national_id(data.get("national_id")):
        # A correction to the national ID: validate the new value and keep it
        # unique within the academy. (An empty value is treated as "leave as-is",
        # so a mandatory ID can't be silently cleared through an edit.)
        national_id, nid_err = _national_id_or_error(data.get("national_id"))
        if nid_err:
            return _err(nid_err, 400)
        cur_mem = player.current_membership()
        academy_id = cur_mem.team.academy_id if cur_mem and cur_mem.team else None
        if academy_id is not None:
            # Serialize against a concurrent create/edit setting the same ID in this
            # academy (no DB unique constraint backs it — see create_player).
            db.session.query(Tla3bnyAcademy.id).filter_by(
                id=academy_id).with_for_update().first()
        dup = (
            _national_id_in_academy(national_id, academy_id, player_id)
            if academy_id is not None else None
        )
        if dup is not None:
            return _err(
                f"لاعب بنفس الرقم القومي مسجّل بالفعل في هذه الأكاديمية ({dup.name})",
                409,
            )
        player.national_id = national_id
    if "position" in data:
        player.position = _clip(data.get("position"), 50)
    if "sub_position" in data:
        player.sub_position = _clip(data.get("sub_position"), 50)
    if "jersey_number" in data:
        cur = player.current_membership()
        if cur:
            new_num = _int(data.get("jersey_number"))
            if new_num is not None:
                conflict = Tla3bnyPlayerTeam.query.filter(
                    Tla3bnyPlayerTeam.team_id == team_id,
                    Tla3bnyPlayerTeam.jersey_number == new_num,
                    Tla3bnyPlayerTeam.end_date == None,  # noqa: E711
                    Tla3bnyPlayerTeam.player_id != player_id,
                ).first()
                if conflict:
                    return _err(f"رقم القميص {new_num} مستخدم بالفعل في هذا الفريق", 409)
            cur.jersey_number = new_num

    # Detect whether new registration papers were uploaded (material change).
    has_new_docs = files is not None and (
        (hasattr(files, "getlist") and any(
            f and getattr(f, "filename", "") != ""
            for f in files.getlist("documents")
        ))
        or bool(files.get("papers"))
    )
    old_photo = player.photo_path
    try:
        if files is not None and files.get("photo"):
            player.photo_path = save_upload(files.get("photo"), kind="image")
        _save_documents(player, data, files)
    except ValueError as e:
        return _err(str(e))

    cur = player.current_membership()
    # Any real change to the player — name, DOB, position, jersey, photo or
    # papers — invalidates existing approvals; the competition admin re-reviews.
    # (Checked before the commit clears the change tracking; a no-op save that
    # changed nothing leaves approvals untouched.)
    player_changed = (
        db.session.is_modified(player)
        or (cur is not None and db.session.is_modified(cur))
        or has_new_docs
    )
    _log("player_updated", "player", player.id, {
        "player_name": player.name,
        "team_id": cur.team_id if cur else None,
        "team_name": cur.team.display_name() if cur and cur.team else None,
    })
    db.session.commit()

    if player_changed:
        Tla3bnyCompetitionPlayer.query.filter(
            Tla3bnyCompetitionPlayer.player_id == player.id,
            Tla3bnyCompetitionPlayer.status.in_(("approved", "rejected")),
        ).update({"status": "pending", "rejection_reason": None})
        db.session.commit()
    if player.photo_path != old_photo:
        upload_gc.delete_if_unused(old_photo)
    return jsonify(player.to_dict(with_files=True))


def _organizer_may_set_photo(user, player: Tla3bnyPlayer) -> bool:
    """True when ``user`` is an organizer of a competition this player is entered
    in (pending or approved). These are the people verifying identities on match
    day, so they may refresh a stale photo an academy uploaded."""
    if user is None:
        return False
    regs = Tla3bnyCompetitionPlayer.query.filter(
        Tla3bnyCompetitionPlayer.player_id == player.id,
        Tla3bnyCompetitionPlayer.status.in_(("pending", "approved")),
    ).all()
    checked: set[int] = set()
    for cp in regs:
        entry = cp.entry
        if entry is None or entry.competition_id in checked:
            continue
        checked.add(entry.competition_id)
        if auth.can_enter_match_data(user, entry.competition_id):
            return True
    return False


@tla3bny_bp.post("/players/<int:player_id>/photo")
@auth.login_required
def organizer_set_player_photo(player_id: int):
    """Let a competition organizer replace a player's identity photo — academies
    sometimes register an old photo, and the organizer wants a current one for
    match-day checks. Deliberately different from the academy's own edit:

      * scoped to the photo ONLY (name/DOB/papers are untouched),
      * bypasses the post-approval / past-deadline edit freeze, and
      * keeps existing approvals as they are — a fresh photo from a trusted
        organizer must not knock an approved player back to pending.

    The swap is audit-logged so there is always a record of who changed it.
    """
    player = Tla3bnyPlayer.query.get_or_404(player_id)
    user = auth.current_user()
    if not _organizer_may_set_photo(user, player):
        return _forbid()
    _data, files = _read_payload()
    if files is None or not files.get("photo"):
        return _err("صورة اللاعب مطلوبة", 400)
    old_photo = player.photo_path
    try:
        player.photo_path = save_upload(files.get("photo"), kind="image")
    except ValueError as e:
        return _err(str(e))
    _log("player_photo_set_by_organizer", "player", player.id, {
        "player_name": player.name,
    })
    db.session.commit()
    upload_gc.delete_if_unused(old_photo)
    return jsonify(player.to_dict(with_files=True))


@tla3bny_bp.post("/players/<int:player_id>/photo/rotate")
@auth.login_required
def organizer_rotate_player_photo(player_id: int):
    """Rotate a player's photo 90° left/right — some are uploaded upside down or
    sideways. Same organizer authority and approval-preserving behaviour as the
    photo replace; the rotated image goes back through the normal validate /
    compress / store path so it stays within the size budget."""
    from PIL import Image, ImageOps

    player = Tla3bnyPlayer.query.get_or_404(player_id)
    user = auth.current_user()
    if not _organizer_may_set_photo(user, player):
        return _forbid()
    if not player.photo_path:
        return _err("لا توجد صورة لتدويرها", 400)
    data, _files = _read_payload()
    direction = str(data.get("direction") or "right").lower()
    if direction not in ("left", "right"):
        return _err("direction must be 'left' or 'right'", 400)
    try:
        raw = storage.read_bytes(player.photo_path)
    except Exception:
        return _err("تعذّر قراءة الصورة الحالية", 400)
    try:
        # Bake in any EXIF orientation first so the rotation is WYSIWYG, then
        # turn 90°. PIL rotates counter-clockwise for a positive angle.
        img = ImageOps.exif_transpose(Image.open(BytesIO(raw)))
        rotated = img.rotate(90 if direction == "left" else -90, expand=True)
        buf = BytesIO()
        rotated.convert("RGB").save(buf, "JPEG", quality=90)
        buf.seek(0)
    except Exception:
        return _err("تعذّر تدوير الصورة", 400)
    fs = FileStorage(stream=buf, filename="rotated.jpg", content_type="image/jpeg")
    old_photo = player.photo_path
    try:
        player.photo_path = save_upload(fs, kind="image")
    except ValueError as e:
        return _err(str(e))
    _log("player_photo_rotated_by_organizer", "player", player.id, {
        "player_name": player.name, "direction": direction,
    })
    db.session.commit()
    # The rotated copy is a new file; the unrotated original is no longer shown.
    upload_gc.delete_if_unused(old_photo)
    return jsonify(player.to_dict(with_files=True))


@tla3bny_bp.put("/players/<int:player_id>/organizer-edit")
@auth.login_required
def organizer_update_player(player_id: int):
    """Let a competition organizer correct a player's profile — name, position,
    jersey number, DOB, national ID — the same way they already can the photo.

    Academies enter this data themselves, and a typo (wrong name, position or
    shirt number) is common. But once the competition starts, or the
    registration deadline passes, the academy's own edit is frozen
    (``_player_edit_locked``), so there is no way for them to fix it. The
    organizer verifying players on match day is the one who still can.

    Same authority as the photo endpoints (any organizer of a competition the
    player is entered in). Like the photo swap it:

      * bypasses the post-approval / past-deadline academy edit freeze, and
      * keeps existing approvals intact — a correction by a trusted organizer
        must not knock an approved player back to pending.

    Scoped to profile fields only (no papers). Audit-logged so there is always a
    record of who changed what.
    """
    player = Tla3bnyPlayer.query.get_or_404(player_id)
    user = auth.current_user()
    if not _organizer_may_set_photo(user, player):
        return _forbid()
    team_id = _player_team_id(player)
    data, _files = _read_payload()

    if data.get("name"):
        new_name = data.get("name").strip()
        if len(new_name) > 200:
            return _err("اسم اللاعب طويل جدًا (الحد الأقصى 200 حرف)")
        player.name = new_name
    if "name_en" in data:
        player.name_en = _clip(data.get("name_en"), 255)
    if "dob" in data:
        dob, dob_err = _parse_date_or_error(data.get("dob"))
        if dob_err:
            return _err(dob_err, 400)
        player.dob = dob
    if _normalize_national_id(data.get("national_id")):
        # Same validation + per-academy uniqueness as the academy's own edit; an
        # empty value means "leave as-is" so a mandatory ID can't be cleared.
        national_id, nid_err = _national_id_or_error(data.get("national_id"))
        if nid_err:
            return _err(nid_err, 400)
        cur_mem = player.current_membership()
        academy_id = cur_mem.team.academy_id if cur_mem and cur_mem.team else None
        if academy_id is not None:
            db.session.query(Tla3bnyAcademy.id).filter_by(
                id=academy_id).with_for_update().first()
        dup = (
            _national_id_in_academy(national_id, academy_id, player_id)
            if academy_id is not None else None
        )
        if dup is not None:
            return _err(
                f"لاعب بنفس الرقم القومي مسجّل بالفعل في هذه الأكاديمية ({dup.name})",
                409,
            )
        player.national_id = national_id
    if "position" in data:
        player.position = _clip(data.get("position"), 50)
    if "sub_position" in data:
        player.sub_position = _clip(data.get("sub_position"), 50)
    if "jersey_number" in data:
        cur = player.current_membership()
        if cur:
            new_num = _int(data.get("jersey_number"))
            if new_num is not None and team_id is not None:
                conflict = Tla3bnyPlayerTeam.query.filter(
                    Tla3bnyPlayerTeam.team_id == team_id,
                    Tla3bnyPlayerTeam.jersey_number == new_num,
                    Tla3bnyPlayerTeam.end_date == None,  # noqa: E711
                    Tla3bnyPlayerTeam.player_id != player_id,
                ).first()
                if conflict:
                    return _err(f"رقم القميص {new_num} مستخدم بالفعل في هذا الفريق", 409)
            cur.jersey_number = new_num

    _log("player_edited_by_organizer", "player", player.id, {
        "player_name": player.name,
        "team_id": team_id,
    })
    db.session.commit()
    # The organizer may see the private shape (papers/national id) — same rule as
    # the profile fetch.
    return jsonify(_player_dict(player))


@tla3bny_bp.post("/players/<int:player_id>/move")
@auth.login_required
def move_player(player_id: int):
    """Move a player to another team: close the current membership, open a new
    one. Allowed for the super admin or the destination team's academy owner."""
    player = Tla3bnyPlayer.query.get_or_404(player_id)
    data = request.get_json(silent=True) or {}
    dest_team_id = _int(data.get("team_id"))
    dest = Tla3bnyTeam.query.get(dest_team_id) if dest_team_id else None
    if dest is None:
        return _err("valid destination team_id is required")
    user = auth.current_user()
    if not auth.can_manage_academy(user, dest.academy_id):
        return _forbid()
    today = _utcnow().date()
    cur = player.current_membership()
    # The mover must also control the player's *current* team — otherwise an
    # academy could pull another academy's player into its own team, ending the
    # victim's membership and deleting their roster entries. Super admin passes both.
    if cur and not auth.can_manage_team(user, cur.team_id):
        return _forbid()

    # Reject moving a provably over-age player into a younger team. The guest
    # age rule only gates lineups, so without this an over-age player could be
    # made a permanent (non-guest) roster member of a younger squad and field
    # freely. A player is too old when born before the category's oldest allowed
    # birth year; fall back to the numeric age label when the year isn't set
    # (same fallback as teams_by_age), so year-less brackets aren't a loophole.
    ac = dest.age_category
    dest_oldest = ac.oldest_birth_year if ac else None
    if dest_oldest is None and ac and ac.label:
        try:
            dest_oldest = int(ac.label)
        except (TypeError, ValueError):
            dest_oldest = None
    if player.dob and dest_oldest is not None and player.dob.year < dest_oldest:
        return _err("اللاعب أكبر من الفئة السنية للفريق الوجهة", 409)

    if cur:
        if cur.team_id == dest_team_id:
            return _err("Player is already on that team")
        old_team_id = cur.team_id
        cur.end_date = _parse_date(data.get("end_date")) or today
        cur.status = "transferred"

        # Remove the player from every competition roster tied to the old team.
        # They are no longer a member, so pending/approved entries are invalid.
        # The destination academy can re-register them in any competition.
        old_entry_ids = [
            e.id for e in
            Tla3bnyCompetitionTeam.query.filter_by(team_id=old_team_id).all()
        ]
        if old_entry_ids:
            Tla3bnyCompetitionPlayer.query.filter(
                Tla3bnyCompetitionPlayer.competition_team_id.in_(old_entry_ids),
                Tla3bnyCompetitionPlayer.player_id == player.id,
            ).delete(synchronize_session=False)

    db.session.add(
        Tla3bnyPlayerTeam(
            player_id=player.id,
            team_id=dest_team_id,
            jersey_number=_int(data.get("jersey_number")),
            start_date=_parse_date(data.get("start_date")) or today,
            status="active",
        )
    )
    db.session.commit()
    return jsonify(player.to_dict())


@tla3bny_bp.delete("/players/<int:player_id>/files/<int:file_id>")
@auth.login_required
def delete_player_file(player_id: int, file_id: int):
    player = Tla3bnyPlayer.query.get_or_404(player_id)
    team_id = _player_team_id(player)
    if team_id is None or not auth.can_manage_team(auth.current_user(), team_id):
        return _forbid()
    locked = _player_edit_locked(player, auth.current_user(), include_reg_closed=True)
    if locked:
        return _err(locked, 403)
    pf = Tla3bnyPlayerFile.query.filter_by(id=file_id, player_id=player_id).first_or_404()
    db.session.delete(pf)
    db.session.commit()
    return jsonify({"message": "deleted"})


@tla3bny_bp.delete("/players/<int:player_id>")
@auth.login_required
def delete_player(player_id: int):
    player = Tla3bnyPlayer.query.get_or_404(player_id)
    team_id = _player_team_id(player)
    if team_id is None or not auth.can_manage_team(auth.current_user(), team_id):
        return _forbid()
    # Block deletion if player has an active competition entry — removing them
    # while approved would silently corrupt the organiser's roster.
    active_entry = Tla3bnyCompetitionPlayer.query.filter(
        Tla3bnyCompetitionPlayer.player_id == player_id,
        Tla3bnyCompetitionPlayer.status.in_(("pending", "approved")),
    ).first()
    if active_entry:
        return _err(
            "لا يمكن حذف لاعب مسجّل في بطولة نشطة — أزِل قيده أولًا أو استخدم نافذة الاستبدال",
            409,
        )
    # Block deletion if player has match events — their goals/cards are part of
    # permanent match records and would become unattributed (NULL player_id) on delete.
    if Tla3bnyMatchEvent.query.filter_by(player_id=player_id).first():
        return _err(
            "لا يمكن حذف لاعب شارك في مباريات — سجلّه محفوظ في سجلات المباريات",
            409,
        )
    player_name = player.name
    db.session.delete(player)
    _log("player_deleted", "player", player_id, {
        "player_name": player_name,
        "team_id": team_id,
    })
    db.session.commit()
    return jsonify({"message": "deleted"})
