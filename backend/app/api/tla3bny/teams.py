import sqlalchemy as sa
from flask import jsonify, request
from sqlalchemy.orm import selectinload

from app.extensions import db, limiter
from app.models import (
    Tla3bnyAgeCategory,
    Tla3bnyAward,
    Tla3bnyCoach,
    Tla3bnyCompetition,
    Tla3bnyCompetitionAge,
    Tla3bnyCompetitionPlayer,
    Tla3bnyCompetitionTeam,
    Tla3bnyMatch,
    Tla3bnyMatchEvent,
    Tla3bnyPlayerTeam,
    Tla3bnyPunishment,
    Tla3bnyTeam,
    Tla3bnyUser,
)
from app.services import notifications, upload_gc
from app.services import tla3bny_auth as auth

from . import tla3bny_bp
from .audit import _log
from ._helpers import (
    _credentials,
    _claim_login,
    _clip,
    _err,
    _forbid,
    _int,
    _parse_date,
    _parse_date_or_error,
    _read_payload,
    _safe_photo_path,
    _today_local,
    _validate_password,
    save_upload,
)
from .academies import _resolve_academy_for_write


@tla3bny_bp.get("/academies/<int:academy_id>/teams")
def list_academy_teams(academy_id: int):
    teams = Tla3bnyTeam.query.filter_by(academy_id=academy_id).all()
    return jsonify([t.to_dict() for t in teams])


@tla3bny_bp.get("/teams/<int:team_id>")
def get_team(team_id: int):
    team = Tla3bnyTeam.query.get_or_404(team_id)
    return jsonify(team.to_dict(with_roster=True))


@tla3bny_bp.post("/academies/<int:academy_id>/teams")
@auth.login_required
def create_team(academy_id: int):
    academy = _resolve_academy_for_write(academy_id)
    if academy is None:
        return _forbid()
    data = request.get_json(silent=True) or {}
    age_id = _int(data.get("age_category_id"))
    if not age_id or not Tla3bnyAgeCategory.query.get(age_id):
        return _err("valid age_category_id is required")
    team = Tla3bnyTeam(
        academy_id=academy.id,
        age_category_id=age_id,
        class_label=(data.get("class_label") or "").strip() or None,
        name=(data.get("name") or "").strip() or None,
        name_en=(data.get("name_en") or "").strip() or None,
        photo_path=_safe_photo_path(data.get("photo_path")),
        description=(data.get("description") or "").strip()[:500] or None,
    )
    db.session.add(team)
    db.session.commit()
    return jsonify(team.to_dict()), 201


@tla3bny_bp.put("/teams/<int:team_id>")
@auth.login_required
def update_team(team_id: int):
    if not auth.can_manage_team(auth.current_user(), team_id):
        return _forbid()
    team = Tla3bnyTeam.query.get_or_404(team_id)
    data = request.get_json(silent=True) or {}
    old_photo = team.photo_path
    if "class_label" in data:
        team.class_label = (data.get("class_label") or "").strip() or None
    if "name" in data:
        team.name = (data.get("name") or "").strip() or None
    if "name_en" in data:
        team.name_en = (data.get("name_en") or "").strip() or None
    if "photo_path" in data:
        team.photo_path = _safe_photo_path(data.get("photo_path"))
    if "description" in data:
        team.description = (data.get("description") or "").strip()[:500] or None
    if "age_category_id" in data and _int(data.get("age_category_id")):
        new_age = _int(data.get("age_category_id"))
        if new_age != team.age_category_id:
            # The team's age is copied into every competition entry and match at
            # registration. Changing it after the team is in play would desync
            # cap lookups, match-team validation and standings, so block it once
            # the team has any entry or match.
            in_play = (
                Tla3bnyCompetitionTeam.query.filter_by(team_id=team_id).first()
                or Tla3bnyMatch.query.filter(
                    sa.or_(
                        Tla3bnyMatch.home_team_id == team_id,
                        Tla3bnyMatch.away_team_id == team_id,
                    )
                ).first()
            )
            if in_play:
                return _err(
                    "لا يمكن تغيير الفئة السنية لفريق مسجّل في بطولة أو له مباريات.",
                    409,
                )
            team.age_category_id = new_age
    db.session.commit()
    if team.photo_path != old_photo:
        upload_gc.delete_if_unused(old_photo)
    return jsonify(team.to_dict())


@tla3bny_bp.delete("/teams/<int:team_id>")
@auth.login_required
def delete_team(team_id: int):
    team = Tla3bnyTeam.query.get_or_404(team_id)
    user = auth.current_user()
    # Only the owning academy or super admin may delete a team (not the team login).
    if not auth.can_manage_academy(user, team.academy_id):
        return _forbid()
    # The match team FKs are intentionally RESTRICT: a team that has played can't
    # be removed without orphaning matches and the standings built from them.
    # Report that clearly instead of letting the delete raise a raw IntegrityError.
    if Tla3bnyMatch.query.filter(
        sa.or_(
            Tla3bnyMatch.home_team_id == team_id,
            Tla3bnyMatch.away_team_id == team_id,
        )
    ).first():
        return _err(
            "لا يمكن حذف فريق له مباريات. احذف مبارياته أو أزله من البطولة أولًا.",
            409,
        )
    db.session.delete(team)
    db.session.commit()
    return jsonify({"message": "deleted"})


@tla3bny_bp.post("/teams/<int:team_id>/account")
@limiter.limit("20 per hour")
@auth.login_required
def set_team_account(team_id: int):
    """The owning academy (or super admin) creates/resets the team manager's
    login — a username and a password they hand to the coach."""
    team = Tla3bnyTeam.query.get_or_404(team_id)
    user = auth.current_user()
    if not auth.can_manage_academy(user, team.academy_id):
        return _forbid()
    data = request.get_json(silent=True) or {}
    username, password = _credentials(data)
    if not username or not password:
        return _err("username and password are required")
    pw_err = _validate_password(password)
    if pw_err:
        return _err(pw_err)

    account = Tla3bnyUser.query.filter_by(role="team", team_id=team.id).first()
    taken = _claim_login(
        username, None, exclude_id=account.id if account else None
    )
    if taken:
        return taken
    if account is None:
        account = Tla3bnyUser(
            role="team", status="active", team_id=team.id, academy_id=team.academy_id
        )
        db.session.add(account)
    account.username = username
    if "@" in username:
        account.email = username
    account.set_password(password)
    db.session.commit()
    return (
        jsonify({"message": "saved", "username": username, "team_id": team.id}),
        201,
    )


@tla3bny_bp.get("/teams/<int:team_id>/account")
@auth.login_required
def get_team_account(team_id: int):
    """Whether this team has a login yet, and under which username. Never the
    password — a forgotten one is reset, not read back."""
    team = Tla3bnyTeam.query.get_or_404(team_id)
    if not auth.can_manage_academy(auth.current_user(), team.academy_id):
        return _forbid()
    account = Tla3bnyUser.query.filter_by(role="team", team_id=team.id).first()
    return jsonify(
        {
            "team_id": team.id,
            "has_account": account is not None,
            "username": account.username or account.email if account else None,
        }
    )


# ── coaches ──────────────────────────────────────────────────────────────────
@tla3bny_bp.get("/coaches/<int:coach_id>")
def get_coach(coach_id: int):
    """Public coach profile: the coach plus the team (and academy) they're on."""
    coach = Tla3bnyCoach.query.get_or_404(coach_id)
    data = coach.to_dict()
    data["team"] = coach.team.to_dict() if coach.team else None
    return jsonify(data)


@tla3bny_bp.post("/teams/<int:team_id>/coaches")
@auth.login_required
def add_coach(team_id: int):
    if not auth.can_manage_team(auth.current_user(), team_id):
        return _forbid()
    Tla3bnyTeam.query.get_or_404(team_id)
    # Like players: coaching staff can't be added until the team is entered in a
    # competition — nothing to attach them to otherwise.
    if not Tla3bnyCompetitionTeam.query.filter_by(team_id=team_id, status="active").first():
        return _err(
            "الفريق لم يُضَف لأي بطولة بعد — تواصل مع المنظّم لإضافته أولًا", 403
        )
    data, files = _read_payload()
    name = (data.get("name") or "").strip()
    if not name:
        return _err("name is required")
    photo = None
    try:
        if files is not None and files.get("photo"):
            photo = save_upload(files.get("photo"), kind="image")
    except ValueError as e:
        return _err(str(e))
    coach = Tla3bnyCoach(
        team_id=team_id,
        name=name,
        name_en=(data.get("name_en") or "").strip() or None,
        role_ar=(data.get("role_ar") or "").strip() or None,
        license=_clip(data.get("license"), 255),
        bio=_clip(data.get("bio"), 5000),
        phone=(data.get("phone") or "").strip() or None,
        photo_path=photo,
        start_date=_parse_date(data.get("start_date")),
        end_date=_parse_date(data.get("end_date")),
        sort_order=_int(data.get("sort_order"), 0),
    )
    db.session.add(coach)
    db.session.commit()
    return jsonify(coach.to_dict()), 201


@tla3bny_bp.put("/coaches/<int:coach_id>")
@auth.login_required
def update_coach(coach_id: int):
    coach = Tla3bnyCoach.query.get_or_404(coach_id)
    if not auth.can_manage_team(auth.current_user(), coach.team_id):
        return _forbid()
    data, files = _read_payload()
    for field in ("name", "name_en", "role_ar", "phone"):
        if field in data:
            setattr(coach, field, (data.get(field) or "").strip() or None)
    if "license" in data:
        coach.license = _clip(data.get("license"), 255)
    if "bio" in data:
        coach.bio = _clip(data.get("bio"), 5000)
    if "start_date" in data:
        coach.start_date = _parse_date(data.get("start_date"))
    if "end_date" in data:
        coach.end_date = _parse_date(data.get("end_date"))
    if "sort_order" in data:
        coach.sort_order = _int(data.get("sort_order"), coach.sort_order)
    old_photo = coach.photo_path
    try:
        if files is not None and files.get("photo"):
            coach.photo_path = save_upload(files.get("photo"), kind="image")
    except ValueError as e:
        return _err(str(e))
    db.session.commit()
    if coach.photo_path != old_photo:
        upload_gc.delete_if_unused(old_photo)
    return jsonify(coach.to_dict())


@tla3bny_bp.delete("/coaches/<int:coach_id>")
@auth.login_required
def delete_coach(coach_id: int):
    coach = Tla3bnyCoach.query.get_or_404(coach_id)
    if not auth.can_manage_team(auth.current_user(), coach.team_id):
        return _forbid()
    if _coach_has_records(coach_id):
        # Deleting would strip the name off their cards and cascade away their
        # honours and punishments (an academy must not be able to erase those), so
        # end the stint instead: they leave the staff, the records stay.
        coach.end_date = coach.end_date or _today_local()
        coach.phone = None
    else:
        db.session.delete(coach)
    db.session.commit()
    return jsonify({"message": "deleted"})


def _coach_has_records(coach_id: int) -> bool:
    return any(
        db.session.query(model.id).filter(model.coach_id == coach_id).first()
        for model in (Tla3bnyMatchEvent, Tla3bnyAward, Tla3bnyPunishment)
    )


# ── players (person + dated membership) ──────────────────────────────────────
def _team_required_documents(team: Tla3bnyTeam) -> tuple[list[str], list[dict]]:
    """The papers this team's players must upload, and where each demand comes
    from.

    Every competition the team is entered in states its own list (its admin
    decides), so a team playing in two competitions must satisfy the union. A
    team not entered anywhere yet falls back to its age category's baseline
    list, which itself falls back to ``codes.TLA3BNY_DEFAULT_PLAYER_DOCS``.
    """
    entries = (
        Tla3bnyCompetitionTeam.query
        .options(
            selectinload(Tla3bnyCompetitionTeam.competition)
            .selectinload(Tla3bnyCompetition.ages),
            selectinload(Tla3bnyCompetitionTeam.competition_age),
        )
        .filter_by(team_id=team.id)
        .join(Tla3bnyCompetitionTeam.competition)
        .order_by(Tla3bnyCompetition.name.asc())
        .all()
    )
    sources = []
    for e in entries:
        if not e.competition:
            continue
        # Use the entry's own sub-competition's papers; fall back to an age match
        # only for legacy rows without a competition_age_id. Matching by age alone
        # picks the wrong sub-competition when two of them share an age, so the
        # academy would be shown — and upload — the wrong paper list.
        cage = e.competition_age or next(
            (a for a in e.competition.ages if a.age_category_id == e.age_category_id),
            None,
        )
        docs = cage.documents if cage else e.competition.documents
        sources.append({
            "competition_id": e.competition_id,
            "competition_name": e.competition.name,
            "documents": docs,
        })
    if not sources:
        age = team.age_category
        sources = [
            {
                "competition_id": None,
                "competition_name": None,
                "documents": age.documents if age else [],
            }
        ]
    merged: list[str] = []
    for src in sources:
        for doc in src["documents"]:
            if doc not in merged:
                merged.append(doc)
    merged.sort()
    return merged, sources


@tla3bny_bp.get("/teams/<int:team_id>/competition-entries")
@auth.login_required
def team_competition_entries(team_id: int):
    """The competitions this team is registered in (active + pending requests),
    plus organizers' invitations still waiting for the academy's answer.

    Used by the academy dashboard to gate and display player registration.
    Only the owning academy / team login (or super admin) may call this.
    """
    if not auth.can_manage_team(auth.current_user(), team_id):
        return _forbid()
    entries = Tla3bnyCompetitionTeam.query.filter(
        Tla3bnyCompetitionTeam.team_id == team_id,
        Tla3bnyCompetitionTeam.status.in_(("active", "pending", "invited")),
    ).all()
    result = []
    for entry in entries:
        comp = entry.competition
        cage = entry.competition_age or Tla3bnyCompetitionAge.query.filter_by(
            competition_id=entry.competition_id,
            age_category_id=entry.age_category_id,
        ).first()
        # Count only active (pending + approved) players against the cap.
        count = Tla3bnyCompetitionPlayer.query.filter(
            Tla3bnyCompetitionPlayer.competition_team_id == entry.id,
            Tla3bnyCompetitionPlayer.status.in_(("pending", "approved")),
        ).count()
        replaced_count = Tla3bnyCompetitionPlayer.query.filter_by(
            competition_team_id=entry.id, status="replaced"
        ).count()
        rejected = Tla3bnyCompetitionPlayer.query.filter_by(
            competition_team_id=entry.id, status="rejected"
        ).all()
        # Players still awaiting the organizer's approval — a newly added player,
        # or one the academy edited (editing resubmits them). The academy needs
        # to see these as "pending" the same way the organizer's approvals list
        # does, so it knows the roster isn't finalised yet.
        pending = Tla3bnyCompetitionPlayer.query.filter_by(
            competition_team_id=entry.id, status="pending"
        ).all()
        replacements_open = cage.replacements_open if cage else False
        # Include the approved roster only when the replacement window is open so
        # the academy can pick which players to remove.
        approved_players: list[dict] = []
        if replacements_open:
            approved = Tla3bnyCompetitionPlayer.query.filter_by(
                competition_team_id=entry.id, status="approved"
            ).all()
            approved_players = [
                {
                    "competition_player_id": cp.id,
                    "player_id": cp.player_id,
                    "player_name": cp.player.name if cp.player else None,
                    "position": cp.player.position if cp.player else None,
                }
                for cp in approved
            ]
        result.append({
            "entry_id": entry.id,
            "competition_id": entry.competition_id,
            "competition_name": comp.name if comp else None,
            "competition_age_id": entry.competition_age_id,
            "sub_competition_name": cage.name if cage else None,
            "status": entry.status,
            "registration_open": comp.registration_open if comp else False,
            # Past the player-registration deadline the academy can no longer add
            # or edit players in this sub-competition (only the organizer can).
            "registration_deadline_passed": cage.registration_deadline_passed if cage else False,
            "max_players": cage.max_players_per_team if cage else None,
            "player_count": count,
            "replacements_open": replacements_open,
            "max_replacements": cage.max_replacements if cage else 5,
            "replacement_count": replaced_count,
            "approved_players": approved_players,
            "rejected_players": [
                {
                    "player_id": cp.player_id,
                    "player_name": cp.player.name if cp.player else None,
                    "rejection_reason": cp.rejection_reason,
                }
                for cp in rejected
            ],
            "pending_players": [
                {
                    "player_id": cp.player_id,
                    "player_name": cp.player.name if cp.player else None,
                }
                for cp in pending
            ],
        })
    return jsonify(result)


@tla3bny_bp.get("/teams/<int:team_id>/joinable-competitions")
@auth.login_required
def joinable_competitions(team_id: int):
    """All sub-competitions the team could request to join.

    Returns every sub-competition whose age matches the team's age and the
    team has not already joined (or requested). Includes closed competitions
    so the academy can still send a request — the admin decides.
    """
    if not auth.can_manage_team(auth.current_user(), team_id):
        return _forbid()
    team = Tla3bnyTeam.query.get_or_404(team_id)
    existing_comp_ids = {
        e.competition_id
        for e in Tla3bnyCompetitionTeam.query.filter_by(team_id=team_id).all()
    }
    cages = (
        Tla3bnyCompetitionAge.query
        .join(Tla3bnyCompetitionAge.competition)
        .filter(
            Tla3bnyCompetitionAge.age_category_id == team.age_category_id,
            Tla3bnyCompetition.id.notin_(existing_comp_ids),
        )
        .order_by(Tla3bnyCompetition.name)
        .all()
    )
    return jsonify([
        {
            "competition_age_id": c.id,
            "competition_id": c.competition_id,
            "competition_name": c.competition.name if c.competition else None,
            "registration_open": c.competition.registration_open if c.competition else False,
            "sub_competition_name": c.name,
            "age_category": c.age_category.label if c.age_category else None,
            "player_registration_deadline": (
                c.player_registration_deadline.isoformat()
                if c.player_registration_deadline else None
            ),
        }
        for c in cages
    ])


@tla3bny_bp.post("/teams/<int:team_id>/request-join")
@auth.login_required
def request_join_competition(team_id: int):
    """Academy requests to join a specific sub-competition.

    Creates a TCompetitionTeam with status='pending'. The competition admin
    must approve before the team can register players.
    """
    if not auth.can_manage_team(auth.current_user(), team_id):
        return _forbid()
    team = Tla3bnyTeam.query.get_or_404(team_id)
    data = request.get_json(silent=True) or {}
    cage_id = _int(data.get("competition_age_id"))
    if not cage_id:
        return _err("competition_age_id is required")
    cage = Tla3bnyCompetitionAge.query.get_or_404(cage_id)
    comp = cage.competition
    if not comp:
        return _err("Competition not found", 404)
    # A team of the same age OR younger may enter (younger plays up); an older
    # team may not play down. oldest_birth_year is higher for younger ages, so the
    # team qualifies when its year >= the sub-competition's. Fall back to an exact
    # age match if either category has no birth year set.
    team_oby = team.age_category.oldest_birth_year if team.age_category else None
    cage_oby = cage.age_category.oldest_birth_year if cage.age_category else None
    if team_oby is not None and cage_oby is not None:
        if team_oby < cage_oby:
            return _err("عمر الفريق أكبر من فئة هذه البطولة الفرعية", 409)
    elif cage.age_category_id != team.age_category_id:
        return _err("Team age does not match sub-competition age", 409)
    if Tla3bnyCompetitionTeam.query.filter_by(
        competition_id=comp.id, team_id=team_id
    ).first():
        return _err("Team has already joined or requested to join this competition", 409)
    # One competition at a time: a team already in another competition that has
    # not yet ended can't enter this one, so its player registrations are never
    # split across two live competitions. The other competition frees the team on
    # the second day after its end date (see Competition.locks_team_entry).
    other_entries = (
        Tla3bnyCompetitionTeam.query
        .filter(
            Tla3bnyCompetitionTeam.team_id == team_id,
            Tla3bnyCompetitionTeam.competition_id != comp.id,
            Tla3bnyCompetitionTeam.status.in_(("pending", "active")),
        )
        .all()
    )
    blocking = next((e for e in other_entries if e.competition and e.competition.locks_team_entry), None)
    if blocking is not None:
        other_name = blocking.competition.name if blocking.competition else ""
        return _err(
            f"الفريق مشترك بالفعل في بطولة \"{other_name}\" ولم تنتهِ بعد. "
            "يمكن الاشتراك في بطولة أخرى بعد انتهاء البطولة الحالية.",
            409,
        )
    entry = Tla3bnyCompetitionTeam(
        competition_id=comp.id,
        team_id=team_id,
        age_category_id=team.age_category_id,
        competition_age_id=cage_id,
        status="pending",
    )
    db.session.add(entry)
    db.session.commit()
    notifications.notify_tla3bny_join_request(entry)  # -> competition admins
    return jsonify(entry.to_dict()), 201


@tla3bny_bp.post("/competition-teams/<int:entry_id>/approve")
@auth.login_required
def approve_team_join(entry_id: int):
    """Competition admin approves a pending team join request."""
    entry = Tla3bnyCompetitionTeam.query.get_or_404(entry_id)
    if not auth.is_competition_admin(auth.current_user(), entry.competition_id):
        return _forbid()
    if entry.status != "pending":
        return _err("Entry is not pending", 409)
    entry.status = "active"
    db.session.flush()
    _log("team_join_approved", "competition_team", entry.id, {
        "team_id": entry.team_id,
        "team_name": entry.team.display_name() if entry.team else None,
        "academy_name": entry.team.academy.name if entry.team and entry.team.academy else None,
    }, competition_id=entry.competition_id)
    # Players are no longer carried over automatically. Approval only admits the
    # team; the academy then registers players for *this* competition — picking
    # who plays and uploading this competition's own required papers — via
    # POST /competition-teams/<id>/players. This keeps each competition's roster
    # and documents its own, even for a team that also played another season.
    db.session.commit()
    notifications.notify_tla3bny_subscription_approved(entry)  # -> the academy
    return jsonify(entry.to_dict())


@tla3bny_bp.post("/competition-teams/<int:entry_id>/reject")
@auth.login_required
def reject_team_join(entry_id: int):
    """Competition admin rejects a pending team join request (deletes it)."""
    entry = Tla3bnyCompetitionTeam.query.get_or_404(entry_id)
    if not auth.is_competition_admin(auth.current_user(), entry.competition_id):
        return _forbid()
    if entry.status != "pending":
        return _err("Entry is not pending", 409)
    _log("team_join_rejected", "competition_team", entry.id, {
        "team_id": entry.team_id,
        "team_name": entry.team.display_name() if entry.team else None,
        "academy_name": entry.team.academy.name if entry.team and entry.team.academy else None,
    }, competition_id=entry.competition_id)
    notifications.notify_tla3bny_subscription_rejected(entry)  # -> the academy, before delete
    db.session.delete(entry)
    db.session.commit()
    return jsonify({"message": "rejected"})


@tla3bny_bp.get("/teams/<int:team_id>/required-documents")
def team_required_documents(team_id: int):
    """The labelled upload slots to show for this team's players."""
    team = (
        Tla3bnyTeam.query
        .options(selectinload(Tla3bnyTeam.age_category))
        .filter_by(id=team_id)
        .first_or_404()
    )
    documents, sources = _team_required_documents(team)
    return jsonify({"documents": documents, "sources": sources})
