"""Admin endpoints for a knockout stage's tree (services.knockout holds the rules).

The tree is drawn tie by tie: each tie has its number from the organiser's
sheet, a column (round), one or two legs, and two sides — a fixed team, or the
winner / loser of an earlier tie. Its matches are created from here once both
teams are known; from then on they are ordinary matches, entered as usual.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from app.extensions import db
from app.models import (
    CompetitionTeam,
    KnockoutRound,
    KnockoutTie,
    Match,
    Stage,
    Team,
    codes,
)
from app.services import auth
from app.services import knockout as ko

knockout_bp = Blueprint("knockout", __name__)


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _text(v, n: int) -> str | None:
    v = (v or "").strip() if isinstance(v, str) else None
    return v[:n] if v else None


def _team_name(tid):
    t = db.session.get(Team, tid) if tid else None
    return (t.club.name_ar or t.club.name_en) if t else None


def _tree(stage: Stage) -> dict:
    """The admin's view: ids to edit by, the resolved teams and the matches."""
    states = ko.resolve(stage.id)
    ties = [st.tie for st in states.values()]
    last = ko.final_round(ties)
    over = ko.round_overrides(stage.id)

    def side(team_id, from_id, takes, resolved):
        return {"team_id": team_id, "from_tie_id": from_id, "takes": takes,
                "team": resolved, "team_name": _team_name(resolved)}

    out = []
    for st in sorted(states.values(), key=lambda s: (s.tie.round_no, s.tie.slot, s.tie.number)):
        t = st.tie
        out.append({
            "id": t.id, "number": t.number, "round_no": t.round_no, "slot": t.slot,
            "legs": t.legs, "is_third_place": t.is_third_place,
            "a": side(t.a_team_id, t.a_from_tie_id, t.a_takes, st.a),
            "b": side(t.b_team_id, t.b_from_tie_id, t.b_takes, st.b),
            "score": None if st.a_goals is None else {
                "a": st.a_goals, "b": st.b_goals, "a_pens": st.a_pens, "b_pens": st.b_pens},
            "winner": st.winner,
            "matches": [{"id": m.id, "leg": m.leg or 1, "status": m.status,
                         "home_team_id": m.home_team_id, "away_team_id": m.away_team_id,
                         "home_score": m.home_score, "away_score": m.away_score}
                        for m in sorted(st.matches, key=lambda m: (m.leg or 1, m.id))],
        })
    rounds = sorted({t.round_no for t in ties if not t.is_third_place} | set(over) - {ko.THIRD_PLACE_ROUND})
    names = [{"round_no": r, "name": ko.round_name(r, last, over),
              "custom": r in over} for r in rounds]
    names.append({"round_no": ko.THIRD_PLACE_ROUND,
                  "name": ko.round_name(ko.THIRD_PLACE_ROUND, last, over),
                  "custom": ko.THIRD_PLACE_ROUND in over})
    return {"stage_id": stage.id, "final_round": last, "rounds": names, "ties": out}


def _knockout_stage(sid: int):
    s = db.session.get(Stage, sid)
    if s is None:
        return None, (jsonify({"error": "المرحلة غير موجودة"}), 404)
    if not s.is_knockout:
        return None, (jsonify({"error": "هذه المرحلة ليست أدوارًا إقصائية"}), 400)
    return s, None


@knockout_bp.get("/api/admin/stages/<int:sid>/knockout")
@auth.login_required
def get_tree(sid: int):
    s, err = _knockout_stage(sid)
    return err or jsonify(_tree(s))


def _apply(t: KnockoutTie, j: dict, stage: Stage) -> str | None:
    """Validate and copy the posted fields onto the tie. Returns an error."""
    has_matches = t.id is not None and Match.query.filter(
        Match.tie_id == t.id, Match.deleted_at.is_(None)).first() is not None

    if "number" in j:
        n = _int(j.get("number"))
        if not n or n < 1 or n > 999:
            return "رقم المباراة غير صحيح"
        # One sequence across the whole competition, like the organiser's sheet.
        clash = (KnockoutTie.query.join(Stage, Stage.id == KnockoutTie.stage_id)
                 .filter(Stage.competition_id == stage.competition_id,
                         KnockoutTie.number == n, KnockoutTie.id != t.id).first())
        if clash:
            return f"الرقم {n} مستخدم لمباراة أخرى في هذه البطولة"
        t.number = n
    if "round_no" in j:
        r = _int(j.get("round_no"))
        if not r or r < 1 or r > 12:
            return "الدور غير صحيح"
        t.round_no = r
    if "slot" in j:
        t.slot = max(0, min(_int(j.get("slot")) or 0, 999))
    if "is_third_place" in j:
        t.is_third_place = bool(j.get("is_third_place"))
    if "legs" in j:
        legs = _int(j.get("legs"))
        if legs not in (1, 2):
            return "عدد المباريات في المواجهة ١ أو ٢"
        if has_matches and legs != t.legs:
            return "للمواجهة مباريات بالفعل: احذفها أولًا لتغيير عدد المباريات"
        t.legs = legs

    enrolled = None
    for key in ("a", "b"):
        if key not in j:
            continue
        if has_matches:
            return "للمواجهة مباريات بالفعل: احذفها أولًا لتغيير الفريقين"
        v = j.get(key) or {}
        team_id, from_id = _int(v.get("team_id")), _int(v.get("from_tie_id"))
        takes = v.get("takes") or ("winner" if from_id else None)
        if team_id and from_id:
            return "اختر فريقًا أو مباراة سابقة، لا الاثنين"
        if team_id:
            if enrolled is None:
                enrolled = {ct.team_id for ct in CompetitionTeam.query.filter_by(
                    competition_id=stage.competition_id)}
            if team_id not in enrolled:
                return "الفريق غير مسجَّل في هذه البطولة"
        if from_id:
            if takes not in codes.TIE_TAKES:
                return "اختر الفائز أو الخاسر"
            src = db.session.get(KnockoutTie, from_id)
            if src is None or src.stage_id != stage.id or src.id == t.id:
                return "المباراة السابقة غير موجودة في هذه المرحلة"
        setattr(t, f"{key}_team_id", team_id)
        setattr(t, f"{key}_from_tie_id", from_id)
        setattr(t, f"{key}_takes", takes if from_id else None)
    return _check_shape(t, stage)


def _check_shape(t: KnockoutTie, stage: Stage) -> str | None:
    """Rules that involve the other ties: a team is placed once, each winner or
    loser goes to one place only, and a side only comes from an earlier column
    (which also rules out loops)."""
    sides = [(t.a_team_id, t.a_from_tie_id, t.a_takes), (t.b_team_id, t.b_from_tie_id, t.b_takes)]
    if t.a_team_id and t.a_team_id == t.b_team_id:
        return "اختر فريقين مختلفين"
    if t.a_from_tie_id and (t.a_from_tie_id, t.a_takes) == (t.b_from_tie_id, t.b_takes):
        return "الجانبان من نفس المباراة السابقة"
    others = KnockoutTie.query.filter(KnockoutTie.stage_id == stage.id,
                                      KnockoutTie.id != t.id).all() if t.id else \
        KnockoutTie.query.filter_by(stage_id=stage.id).all()
    for team_id, from_id, takes in sides:
        if team_id:
            for o in others:
                if team_id in (o.a_team_id, o.b_team_id):
                    return f"الفريق موجود بالفعل في المباراة م {o.number}"
        if from_id:
            src = next((o for o in others if o.id == from_id), None)
            if src is not None and src.round_no >= t.round_no:
                return f"المباراة م {src.number} ليست في دور سابق"
            for o in others:
                if (o.a_from_tie_id, o.a_takes) == (from_id, takes) or \
                        (o.b_from_tie_id, o.b_takes) == (from_id, takes):
                    word = "خاسر" if takes == "loser" else "فائز"
                    return f"{word} هذه المباراة يذهب بالفعل إلى م {o.number}"
    # Ties fed by this one must still sit in a later column.
    for o in others:
        if t.id and t.id in (o.a_from_tie_id, o.b_from_tie_id) and o.round_no <= t.round_no:
            return f"المباراة م {o.number} تعتمد على هذه المباراة ويجب أن تكون في دور لاحق"
    return None


@knockout_bp.post("/api/admin/stages/<int:sid>/ties")
@auth.role_required("editor")
def create_tie(sid: int):
    s, err = _knockout_stage(sid)
    if err:
        return err
    j = request.get_json(silent=True) or {}
    if "number" not in j or "round_no" not in j:
        return jsonify({"error": "رقم المباراة والدور مطلوبان"}), 400
    t = KnockoutTie(stage_id=s.id, legs=1, slot=0, is_third_place=False)
    error = _apply(t, j, s)
    if error:
        db.session.rollback()
        return jsonify({"error": error}), 400
    db.session.add(t)
    db.session.commit()
    return jsonify(_tree(s)), 201


@knockout_bp.patch("/api/admin/ties/<int:tid>")
@auth.role_required("editor")
def update_tie(tid: int):
    t = db.session.get(KnockoutTie, tid)
    if t is None:
        return jsonify({"error": "المواجهة غير موجودة"}), 404
    s = t.stage
    j = request.get_json(silent=True) or {}
    with db.session.no_autoflush:
        error = _apply(t, j, s)
    if error:
        db.session.rollback()
        return jsonify({"error": error}), 400
    _relabel(s)
    db.session.commit()
    return jsonify(_tree(s))


@knockout_bp.delete("/api/admin/ties/<int:tid>")
@auth.role_required("editor")
def delete_tie(tid: int):
    t = db.session.get(KnockoutTie, tid)
    if t is None:
        return jsonify({"error": "المواجهة غير موجودة"}), 404
    s = t.stage
    n = Match.query.filter(Match.tie_id == t.id, Match.deleted_at.is_(None)).count()
    if n:
        return jsonify({"error": f"لا يمكن الحذف: للمواجهة {n} مباراة. احذفها أولًا"}), 409
    # Sides fed by this tie go back to empty; soft-deleted matches become plain.
    for o in KnockoutTie.query.filter_by(stage_id=s.id).all():
        if o.a_from_tie_id == t.id:
            o.a_from_tie_id, o.a_takes = None, None
        if o.b_from_tie_id == t.id:
            o.b_from_tie_id, o.b_takes = None, None
    Match.query.filter_by(tie_id=t.id).update({"tie_id": None, "leg": None})
    db.session.delete(t)
    db.session.commit()
    return jsonify(_tree(s))


@knockout_bp.put("/api/admin/stages/<int:sid>/knockout/rounds")
@auth.role_required("editor")
def set_round_names(sid: int):
    """Type over the automatic round names; an empty name goes back to automatic.
    The tie matches' round labels follow, so the match lists say the same."""
    s, err = _knockout_stage(sid)
    if err:
        return err
    rows = (request.get_json(silent=True) or {}).get("rounds")
    if not isinstance(rows, list):
        return jsonify({"error": "لا توجد أدوار"}), 400
    have = {r.round_no: r for r in KnockoutRound.query.filter_by(stage_id=s.id)}
    for row in rows:
        rno = _int((row or {}).get("round_no"))
        if rno is None or rno < 0 or rno > 12:
            continue
        ar, en = _text(row.get("name_ar"), 80), _text(row.get("name_en"), 80)
        cur = have.get(rno)
        if not ar and not en:
            if cur is not None:
                db.session.delete(cur)
                del have[rno]
        elif cur is None:
            have[rno] = KnockoutRound(stage_id=s.id, round_no=rno, name_ar=ar, name_en=en)
            db.session.add(have[rno])
        else:
            cur.name_ar, cur.name_en = ar, en
    db.session.flush()
    _relabel(s)
    db.session.commit()
    return jsonify(_tree(s))


def _relabel(stage: Stage) -> None:
    """Keep every tie match's round label in step with its round's name."""
    ties = KnockoutTie.query.filter_by(stage_id=stage.id).all()
    for t in ties:
        for m in Match.query.filter(Match.tie_id == t.id).all():
            label = ko.match_round_label(t, m.leg or 1, ties)
            m.round_label_ar = m.round_label_en = label


@knockout_bp.post("/api/admin/ties/<int:tid>/matches")
@auth.role_required("editor")
def create_tie_matches(tid: int):
    """Create the tie's match (or both legs) once its two teams are known.
    `home` names the side that hosts the first leg — the organiser decides it."""
    t = db.session.get(KnockoutTie, tid)
    if t is None:
        return jsonify({"error": "المواجهة غير موجودة"}), 404
    if Match.query.filter(Match.tie_id == t.id, Match.deleted_at.is_(None)).first():
        return jsonify({"error": "مباريات هذه المواجهة موجودة بالفعل"}), 409
    st = ko.resolve(t.stage_id).get(t.id)
    if st is None or st.a is None or st.b is None:
        return jsonify({"error": "لم يُعرف الفريقان بعد"}), 400
    home = (request.get_json(silent=True) or {}).get("home", "a")
    first = (st.a, st.b) if home != "b" else (st.b, st.a)
    ties = KnockoutTie.query.filter_by(stage_id=t.stage_id).all()
    made = []
    for leg in range(1, t.legs + 1):
        h, a = first if leg == 1 else (first[1], first[0])
        label = ko.match_round_label(t, leg, ties)
        m = Match(stage_id=t.stage_id, home_team_id=h, away_team_id=a, tie_id=t.id, leg=leg,
                  round_label_ar=label, round_label_en=label, status="scheduled")
        db.session.add(m)
        made.append(m)
    db.session.commit()
    return jsonify({**_tree(t.stage), "created": [m.id for m in made]}), 201
