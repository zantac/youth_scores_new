"""The knockout tree: who fills each side of a tie, and who went through.

Nothing here is stored. A tie's sides are a fixed team or "the winner / loser
of an earlier tie", and the winner is read from the tie's matches each time, so
a corrected result moves the right team on by itself.

Winner rules (the owner's, Dec 2026):
- one leg: the score, then the penalty shoot-out;
- two legs: the aggregate, then the shoot-out after the second leg;
- no away-goals rule.

A match exists only once both teams are known. When a corrected result changes
who went through, a next match that has not been played yet gets the new team;
one already played blocks the correction (see check_and_swap).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.extensions import db
from app.models import KnockoutRound, KnockoutTie, Match, MatchPlayer, Stage, codes

# Counted back from the final: 0 = the final, 1 = the semi-finals, ...
_AUTO_NAMES = [
    ("النهائي", "Final"),
    ("نصف النهائي", "Semi-finals"),
    ("ربع النهائي", "Quarter-finals"),
    ("دور الـ16", "Round of 16"),
    ("دور الـ32", "Round of 32"),
    ("دور الـ64", "Round of 64"),
]
THIRD_PLACE_ROUND = 0
_THIRD_PLACE_NAME = ("تحديد المركز الثالث", "Third place")


@dataclass
class TieState:
    tie: KnockoutTie
    a: int | None = None          # team id filling side a, once known
    b: int | None = None
    matches: list[Match] = field(default_factory=list)
    a_goals: int | None = None    # the score (aggregate over two legs), a's view
    b_goals: int | None = None
    a_pens: int | None = None
    b_pens: int | None = None
    winner: int | None = None
    loser: int | None = None


def final_round(ties) -> int:
    return max((t.round_no for t in ties if not t.is_third_place), default=0)


def round_name(round_no: int, last: int, overrides: dict | None = None) -> dict:
    """{ar, en} for a column: the admin's name when typed, else counted back from
    the final (a round with only a couple of matches is still «دور الـ32» if it
    sits five columns from the final)."""
    o = (overrides or {}).get(round_no)
    if o and (o.name_ar or o.name_en):
        return {"ar": o.name_ar or o.name_en or "", "en": o.name_en or o.name_ar or ""}
    if round_no == THIRD_PLACE_ROUND:
        ar, en = _THIRD_PLACE_NAME
    elif 0 <= last - round_no < len(_AUTO_NAMES):
        ar, en = _AUTO_NAMES[last - round_no]
    else:
        ar, en = f"الدور {round_no}", f"Round {round_no}"
    return {"ar": ar, "en": en}


def round_overrides(stage_id: int) -> dict:
    return {r.round_no: r for r in KnockoutRound.query.filter_by(stage_id=stage_id).all()}


def tie_round_name(tie: KnockoutTie, ties=None) -> dict:
    ties = ties if ties is not None else KnockoutTie.query.filter_by(stage_id=tie.stage_id).all()
    rno = THIRD_PLACE_ROUND if tie.is_third_place else tie.round_no
    return round_name(rno, final_round(ties), round_overrides(tie.stage_id))


def match_round_label(tie: KnockoutTie, leg: int, ties=None) -> str:
    """The round label a tie's match carries in the ordinary match lists."""
    name = tie_round_name(tie, ties)["ar"]
    if tie.legs == 2:
        name += " - " + ("ذهاب" if leg == 1 else "إياب")
    return name


def _played(m: Match) -> bool:
    return (m.deleted_at is None and m.status == codes.MATCH_STATUS_COMPLETED
            and m.home_score is not None and m.away_score is not None)


def _score(st: TieState) -> None:
    """Fill the score and the winner from the tie's matches."""
    if st.a is None or st.b is None:
        return
    pair = {st.a, st.b}
    legs = [m for m in st.matches if m.deleted_at is None
            and {m.home_team_id, m.away_team_id} == pair]
    if not legs:
        return
    legs.sort(key=lambda m: (m.leg or 1, m.id))
    need = st.tie.legs
    if len(legs) < need or not all(_played(m) for m in legs[:need]):
        # Show what has been played so far, but no winner yet.
        done = [m for m in legs[:need] if _played(m)]
        if not done:
            return
        legs = done
        decided = False
    else:
        legs = legs[:need]
        decided = True

    a_goals = b_goals = 0
    for m in legs:
        if m.home_team_id == st.a:
            a_goals += m.home_score; b_goals += m.away_score
        else:
            a_goals += m.away_score; b_goals += m.home_score
    st.a_goals, st.b_goals = a_goals, b_goals
    last = legs[-1]
    if last.home_penalty_score is not None and last.away_penalty_score is not None:
        if last.home_team_id == st.a:
            st.a_pens, st.b_pens = last.home_penalty_score, last.away_penalty_score
        else:
            st.a_pens, st.b_pens = last.away_penalty_score, last.home_penalty_score
    if not decided:
        return
    if a_goals != b_goals:
        st.winner = st.a if a_goals > b_goals else st.b
    elif st.a_pens is not None and st.a_pens != st.b_pens:
        st.winner = st.a if st.a_pens > st.b_pens else st.b
    if st.winner is not None:
        st.loser = st.b if st.winner == st.a else st.a


def _side(states: dict, team_id, from_id, takes) -> int | None:
    if team_id:
        return team_id
    src = states.get(from_id) if from_id else None
    if src is None:
        return None
    return src.loser if takes == "loser" else src.winner


def resolve(stage_id: int) -> dict[int, TieState]:
    """tie id -> its state, earlier rounds first so later sides can read them."""
    ties = (KnockoutTie.query.filter_by(stage_id=stage_id)
            .order_by(KnockoutTie.round_no, KnockoutTie.id).all())
    if not ties:
        return {}
    by_tie: dict[int, list[Match]] = {}
    for m in Match.query.filter(Match.tie_id.in_([t.id for t in ties]),
                                Match.deleted_at.is_(None)).all():
        by_tie.setdefault(m.tie_id, []).append(m)
    states: dict[int, TieState] = {}
    for t in ties:
        st = TieState(tie=t, matches=by_tie.get(t.id, []))
        st.a = _side(states, t.a_team_id, t.a_from_tie_id, t.a_takes)
        st.b = _side(states, t.b_team_id, t.b_from_tie_id, t.b_takes)
        _score(st)
        states[t.id] = st
    return states


def snapshot(stage_id: int) -> dict[int, tuple]:
    """Who fills each side right now, to compare before and after a change."""
    return {tid: (st.a, st.b) for tid, st in resolve(stage_id).items()}


def check_and_swap(stage_id: int, before: dict[int, tuple]) -> str | None:
    """After a result change (not yet committed): move the new team into every
    next match that is not played yet. Returns an error to show — the caller
    rolls back — when a next match was already played, has a line-up, or would
    lose a team that is no longer known."""
    after = resolve(stage_id)
    for tid, st in after.items():
        old = before.get(tid)
        if old is None or old == (st.a, st.b):
            continue
        live = [m for m in st.matches if m.deleted_at is None]
        if not live:
            continue
        no = st.tie.number
        for m in live:
            if _played(m) or m.status == "live":
                return (f"لا يمكن تغيير النتيجة: المباراة م {no} التالية لُعبت بالفعل. "
                        "عدّل نتيجتها أو احذفها أولًا")
            if MatchPlayer.query.filter_by(match_id=m.id).first() or m.goals or m.cards:
                return (f"لا يمكن تغيير النتيجة: للمباراة م {no} التالية تشكيلة أو أحداث مسجّلة. "
                        "احذفها أولًا")
        for side, (was, now) in enumerate(zip(old, (st.a, st.b))):
            if was == now:
                continue
            if now is None:
                return (f"لا يمكن ترك الفائز غير محدد: مباراة م {no} أُنشئت بالفعل. "
                        "احذفها أولًا")
            for m in live:
                if m.home_team_id == was:
                    m.home_team_id = now
                elif m.away_team_id == was:
                    m.away_team_id = now
    db.session.flush()
    return None


def tie_stage_ids(match_ids) -> set[int]:
    """The stages of those matches that are legs of a tie."""
    rows = (db.session.query(KnockoutTie.stage_id)
            .join(Match, Match.tie_id == KnockoutTie.id)
            .filter(Match.id.in_(list(match_ids))).distinct().all())
    return {r[0] for r in rows}


# ── what the clients draw ──────────────────────────────────────────────────

def _side_dto(team_id, from_id, takes, numbers) -> dict:
    if team_id:
        return {"team_id": str(team_id)}
    if from_id and from_id in numbers:
        return {"from": numbers[from_id], "takes": takes or "winner"}
    return {}


def stage_tree(stage: Stage, states: dict[int, TieState] | None = None) -> dict | None:
    """A knockout stage's tree for the public feed, or None when it has none.
    Sides and winners are team ids; the clients take names and logos from the
    competition's team list, and scores from here (already summed over legs)."""
    states = states if states is not None else resolve(stage.id)
    if not states:
        return None
    ties = [st.tie for st in states.values()]
    last = final_round(ties)
    over = round_overrides(stage.id)
    numbers = {t.id: t.number for t in ties}
    rounds = sorted({t.round_no for t in ties if not t.is_third_place})
    out = []
    for st in sorted(states.values(), key=lambda s: (s.tie.round_no, s.tie.slot, s.tie.number)):
        t = st.tie
        out.append({
            "number": t.number,
            "round": THIRD_PLACE_ROUND if t.is_third_place else t.round_no,
            "slot": t.slot,
            "legs": t.legs,
            "third_place": t.is_third_place,
            "a": {**_side_dto(t.a_team_id, t.a_from_tie_id, t.a_takes, numbers),
                  "team": str(st.a) if st.a else None},
            "b": {**_side_dto(t.b_team_id, t.b_from_tie_id, t.b_takes, numbers),
                  "team": str(st.b) if st.b else None},
            "score": None if st.a_goals is None else {
                "a": st.a_goals, "b": st.b_goals, "a_pens": st.a_pens, "b_pens": st.b_pens},
            "winner": str(st.winner) if st.winner else None,
            "matches": [{"id": str(m.id), "leg": m.leg or 1}
                        for m in sorted(st.matches, key=lambda m: (m.leg or 1, m.id))],
        })
    names = [{"round": r, "name": round_name(r, last, over)} for r in rounds]
    if any(t.is_third_place for t in ties):
        names.append({"round": THIRD_PLACE_ROUND,
                      "name": round_name(THIRD_PLACE_ROUND, last, over)})
    return {"stage_id": str(stage.id), "rounds": names, "ties": out}
