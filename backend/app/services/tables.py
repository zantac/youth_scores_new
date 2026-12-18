"""Assemble standings for a competition out of the database."""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy.orm import joinedload

from app.models import (
    Competition, CompetitionTeam, Group, GroupTeam, Match, Stage, StageTeam, Team,
)
from app.services.standings import calculate


def competition_matches(competition_id: int) -> list[Match]:
    return (
        Match.query.join(Stage)
        .filter(Stage.competition_id == competition_id)
        .filter(Match.deleted_at.is_(None))
        .options(joinedload(Match.stage))
        .all()
    )


def competition_teams(competition_id: int) -> list[Team]:
    return (
        Team.query.join(CompetitionTeam)
        .filter(CompetitionTeam.competition_id == competition_id)
        .order_by(CompetitionTeam.id)
        .all()
    )


def deductions_of(competition_id: int) -> dict[int, int]:
    """Points docked from each team in this competition, by team id."""
    return {
        ct.team_id: ct.point_deduction
        for ct in CompetitionTeam.query.filter_by(competition_id=competition_id).all()
        if ct.point_deduction
    }


# A competition's groups in display order. Callers must join Stage.
GROUP_ORDER = (Stage.stage_order, Stage.id, Group.sort_order, Group.id)


def groups_of(competition_id: int) -> list[Group]:
    # Order by the admin's sort_order (then id) — not name, where «المجموعة 10»
    # would sort before «المجموعة 2» — so the standings follow the admin's
    # up/down arrangement, matching the public group lists. sort_order counts
    # within a stage, so stages come first; otherwise a second stage's groups
    # are shuffled in among the first stage's.
    return (
        Group.query.join(Stage)
        .filter(Stage.competition_id == competition_id)
        .order_by(*GROUP_ORDER)
        .all()
    )


def league_stages(competition_id: int) -> list[Stage]:
    """The stages that produce a table, first to last."""
    return [s for s in Stage.query.filter_by(competition_id=competition_id)
            .order_by(Stage.stage_order).all() if not s.is_knockout]


def counted_stage_ids(stage: Stage, stages: list[Stage], with_groups: set[int]) -> set[int]:
    """The stages whose matches count in the table of one of `stage`'s groups.

    Its own, and the earlier ones it carries on from, back to the last stage that
    itself started from zero. Not a later stage that has groups of its own
    (`with_groups`): those results belong in that stage's tables. A later stage
    without groups has no table, so its matches still count here.
    """
    if not stage.carries_points:
        return {stage.id}
    ids = {stage.id}
    for s in reversed([s for s in stages if s.stage_order < stage.stage_order]):
        ids.add(s.id)
        if not s.carries_points:
            break
    ids |= {s.id for s in stages
            if s.stage_order > stage.stage_order and s.id not in with_groups}
    return ids


def _names_group(label: str | None, group: Group) -> bool:
    label = (label or "").strip()
    return bool(label) and label in {(group.name_ar or "").strip(), (group.name_en or "").strip()}


def _moved_from_group(m: Match, group: Group, ids: set[int], groups: list[Group]) -> bool:
    """A match of this group that was filed under a later stage.

    When qualifiers take their mutual results into the next phase, those matches
    are moved to that stage but keep this group's label. They were played in this
    group, so its table keeps them too.
    """
    if m.home_team_id not in ids or m.away_team_id not in ids:
        return False
    if m.group_id is not None:
        return m.group_id == group.id
    if not _names_group(m.round_label_ar or m.round_label_en, group):
        return False
    # Unless the later stage has a group of the same name, which it then means.
    return not any(g.stage_id == m.stage_id and g.id != group.id
                   and _names_group(m.round_label_ar or m.round_label_en, g)
                   for g in groups)


def _tables_without_groups(matches, teams, docked, stages: list[Stage]) -> list[dict]:
    """One unnamed table -- or, when a later stage starts from zero, one for each
    run of stages, named after the last of the run."""
    runs: list[list[Stage]] = []
    for s in stages:
        if runs and s.carries_points:
            runs[-1].append(s)
        else:
            runs.append([s])
    played = []
    for run in runs:
        ids = {s.id for s in run}
        ms = [m for m in matches if m.stage_id in ids]
        if ms:
            played.append((run[-1], ms))
    if len(played) < 2:
        return [{"group": None, "standings": calculate(matches, teams, deductions=docked)}]
    out = []
    for stage, ms in played:
        in_run = {t for m in ms for t in (m.home_team_id, m.away_team_id)}
        out.append({
            "group": SimpleNamespace(
                name_ar=stage.name_ar or stage.name_en or f"المرحلة {stage.stage_order}",
                name_en=stage.name_en or stage.name_ar or f"Stage {stage.stage_order}"),
            "standings": calculate(ms, teams, team_ids=in_run, deductions=docked),
        })
    return out


def stage_team_lists(competition_id: int) -> dict[int, set[int]]:
    """stage_id -> its chosen teams, for the competition's stages that have a
    list (StageTeam). Stages without one are absent."""
    out: dict[int, set[int]] = {}
    for sid, tid in (StageTeam.query.join(Stage, Stage.id == StageTeam.stage_id)
                     .filter(Stage.competition_id == competition_id)
                     .with_entities(StageTeam.stage_id, StageTeam.team_id)):
        out.setdefault(sid, set()).add(tid)
    return out


def _stage_unit(stage: Stage) -> SimpleNamespace:
    """A league stage's team list, standing in for a group: its table is named
    after the stage and filed under it."""
    return SimpleNamespace(
        id=None, stage=stage, stage_id=stage.id,
        name_ar=stage.name_ar or stage.name_en or f"المرحلة {stage.stage_order}",
        name_en=stage.name_en or stage.name_ar or f"Stage {stage.stage_order}",
    )


def _tables_with_stage_lists(matches, teams, docked, stages: list[Stage],
                             listed: dict[int, set[int]]) -> list[dict]:
    """Tables for a competition without groups where some league stages name
    their teams.

    Stages run together as before (a stage that carries its points joins the
    run before it), except that a stage with a team list always opens its own
    table. That table holds just its teams and, when the stage carries its
    points, counts their earlier matches too -- back to the last stage that
    started from zero -- so they keep their points and goals. A stage that
    starts from zero counts only its own matches (and any later stages that
    carry on from it). Every table is filed under a stage, so the clients give
    each stage its own tab.
    """
    runs: list[list[Stage]] = []
    for s in stages:
        if runs and s.carries_points and s.id not in listed:
            runs[-1].append(s)
        else:
            runs.append([s])
    out = []
    for run in runs:
        first = run[0]
        ids = {s.id for s in run}
        if first.id in listed:
            counted = set(ids)
            if first.carries_points:
                for s in reversed([s for s in stages if s.stage_order < first.stage_order]):
                    counted.add(s.id)
                    if not s.carries_points:
                        break
            ms = [m for m in matches if m.stage_id in counted]
            out.append({"group": _stage_unit(first),
                        "standings": calculate(ms, teams, team_ids=listed[first.id],
                                               deductions=docked)})
            continue
        ms = [m for m in matches if m.stage_id in ids]
        if not ms:
            continue
        played = {t for m in ms for t in (m.home_team_id, m.away_team_id)}
        out.append({"group": _stage_unit(run[-1]),
                    "standings": calculate(ms, teams, team_ids=played, deductions=docked)})
    return out


def standings_by_group(
    competition_id: int,
    *,
    teams: list[Team] | None = None,
    matches: list[Match] | None = None,
    groups: list[Group] | None = None,
    group_team_ids: dict[int, set[int]] | None = None,
    deductions: dict[int, int] | None = None,
    stage_teams: dict[int, set[int]] | None = None,
) -> list[dict]:
    """One table per group, or a single unnamed table when there are no groups
    (see `_tables_without_groups`).

    Teams are partitioned by their group, while their matches against everyone
    else still count -- within the stages the group's table covers (see
    `counted_stage_ids`). A league stage without groups that names its teams
    (StageTeam) gets a table of its own, treated just like a group of that
    stage; with no such stage, nothing here changes.

    All inputs may be passed in pre-loaded: the competition page already fetches
    the teams, matches, groups, group memberships and deductions, so it hands them
    over rather than have this re-run the same five queries (and the per-group
    GroupTeam fan-out) a second time. Anything omitted is queried as before.
    """
    teams = teams if teams is not None else competition_teams(competition_id)
    matches = matches if matches is not None else competition_matches(competition_id)
    groups = groups if groups is not None else groups_of(competition_id)
    docked = deductions if deductions is not None else deductions_of(competition_id)
    stage_teams = stage_teams if stage_teams is not None else stage_team_lists(competition_id)

    stages = league_stages(competition_id)

    members = {
        g.id: (group_team_ids.get(g.id, set())
               if group_team_ids is not None
               else {gt.team_id for gt in GroupTeam.query.filter_by(group_id=g.id).all()})
        for g in groups
    }
    with_groups = {g.stage_id for g in groups if members[g.id]}
    # League stages with a team list and no groups of their own (groups win).
    listed = {s.id: stage_teams[s.id] for s in stages
              if stage_teams.get(s.id) and s.id not in with_groups}

    if not with_groups:
        if listed:
            return _tables_with_stage_lists(matches, teams, docked, stages, listed)
        if not groups:
            return _tables_without_groups(matches, teams, docked, stages)

    # Each listed stage is one more "group", placed in stage order among them.
    units: list[tuple] = [(g, members[g.id]) for g in groups]
    if listed:
        by_id = {s.id: s for s in stages}
        units += [(_stage_unit(by_id[sid]), ids) for sid, ids in listed.items()]
        units.sort(key=lambda u: u[0].stage.stage_order)  # stable: groups keep their order
        with_groups |= set(listed)

    out = []
    grouped: set[int] = set()
    for g, ids in units:
        if not ids:
            continue
        grouped |= ids
        counted = counted_stage_ids(g.stage, stages, with_groups)
        real = isinstance(g, Group)
        ms = [m for m in matches if m.stage_id in counted
              or (real and g.stage.carries_points and _moved_from_group(m, g, ids, groups))]
        out.append(
            {"group": g,
             "standings": calculate(ms, teams, team_ids=ids, deductions=docked)}
        )

    # A competition can have groups and still leave some teams out of them.
    ungrouped = {t.id for t in teams} - grouped
    if ungrouped:
        out.append(
            {"group": None, "standings": calculate(matches, teams, team_ids=ungrouped,
                                                   deductions=docked)}
        )
    return out
