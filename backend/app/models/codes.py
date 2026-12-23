"""Controlled vocabularies for the coded string columns."""

# Match.status
# Deviates from the design doc, which said scheduled/played/postponed:
# "completed" is what the existing JSON feed and both clients already use,
# and "live" is needed for in-progress score updates.
MATCH_STATUS = ("scheduled", "live", "completed", "postponed", "cancelled")
MATCH_STATUS_COMPLETED = "completed"

# Stage.type
STAGE_TYPE = ("group", "league", "knockout")
STAGE_TYPE_KNOCKOUT = "knockout"

# KnockoutTie side: which team of an earlier tie fills it.
TIE_TAKES = ("winner", "loser")

# PlayerTeam.status
PLAYER_TEAM_STATUS = ("active", "transferred", "loaned")

# MatchCard.card_type
CARD_TYPE = ("yellow", "second_yellow", "red")

# MatchPenaltyShootout.result
PENALTY_RESULT = ("scored", "missed", "saved", "off_target")

# How a penalty in play was missed (MatchMissedPenalty.outcome and tla3bny's
# missed_penalty event): kept out by the keeper, or wide / over / off the post.
MISSED_PENALTY_OUTCOME = ("saved", "off_target")

# Player.preferred_foot
PREFERRED_FOOT = ("left", "right", "both")

# MatchPlayer.position
POSITION = ("GK", "RB", "LB", "CB", "CDM", "CM", "CAM", "RM", "LM", "RW", "LW", "ST", "CF")

# AdminUser.role
ADMIN_ROLE = ("superadmin", "editor", "clerk")

# ── tla3bny (LeagueHub subdomain) vocabularies ──────────────────────────────
# The tla3bny league-management subsystem is a self-contained set of tla3bny_*
# tables; its coded columns keep the original LeagueHub vocabulary rather than
# the youthscores one (e.g. match status "finished", not "completed").

# Tla3bnyUser.role — one account table serves every actor:
#   super_admin        — runs the whole subdomain
#   competition_admin  — assigned to one or more competitions
#   academy            — an academy's own login (academy_id set)
#   team               — a per-team coach login (team_id + academy_id set)
TLA3BNY_USER_ROLE = ("super_admin", "competition_admin", "academy", "team")
# Tla3bnyUser.status — every account is "active" on creation; academy
# registration is open. "suspended" is the super admin's off switch. The old
# pending/approved/rejected values stay in the vocabulary so rows written before
# registration was opened still validate.
TLA3BNY_USER_STATUS = (
    "active",
    "suspended",
    "pending",
    "approved",
    "rejected",
)
# Tla3bnyAcademy.status — an academy is "approved" the moment it registers;
# "suspended"/"rejected" are the super admin's way of taking one off the site.
TLA3BNY_ACADEMY_STATUS = ("approved", "suspended", "pending", "rejected")
# Tla3bnyPlayerTeam.status — a player's dated membership on a team.
TLA3BNY_MEMBERSHIP_STATUS = ("active", "transferred", "loaned")
# Tla3bnyCompetition.status
TLA3BNY_COMPETITION_STATUS = ("draft", "active", "finished")
# Tla3bnyStage.type — same shape as the youthscores STAGE_TYPE, kept separate so
# the subsystem stays self-contained.
TLA3BNY_STAGE_TYPE = ("group", "league", "knockout")
TLA3BNY_STAGE_TYPE_KNOCKOUT = "knockout"
# Tla3bnyCompetitionTeam.status — a team's registration in a competition.
# "pending": the academy asked to join, the organizer decides.
# "invited": an organizer added the team, the academy decides. Until the academy
# accepts, the entry gives the organizer no access to the team's players' papers.
TLA3BNY_ENTRY_STATUS = ("active", "withdrawn", "pending", "invited")
# Tla3bnyCompetitionAdmin.role — a co-organizer's capability level.
# "collaborator" has every organizer permission except managing the roster
# (owner-only); "data_entry" may only enter match data (fixtures/results/lineups)
# and optionally chat, approves nothing, and receives no notifications.
TLA3BNY_ORGANIZER_ROLE = ("collaborator", "data_entry")
# Tla3bnyCompetitionPlayer.status — per-competition roster approval by that
# competition's admin.
TLA3BNY_PLAYER_STATUS = ("pending", "approved", "rejected", "replaced")
# Tla3bnyMatch.status
TLA3BNY_MATCH_STATUS = ("scheduled", "live", "completed", "postponed", "cancelled", "finished")
TLA3BNY_MATCH_STATUS_FINISHED = "completed"
# A result has been entered under EITHER status ("completed" is the value
# enter_result writes; "finished" is the legacy/imported equivalent). Any query for
# "done matches" — standings, stats, scorers, awards, ban-serving — must count both;
# counting one silently drops rows (this already happened once). Single source here.
TLA3BNY_MATCH_DONE = ("completed", "finished")
# The player registration papers required by default. A competition's admin sets
# its own list (Tla3bnyCompetition.required_documents) and the super admin can
# set a per-age list (Tla3bnyAgeCategory.required_documents); this is the
# fallback when neither has a custom list.
TLA3BNY_DEFAULT_PLAYER_DOCS = (
    "شهادة الميلاد",
    "خطاب من المدرسة",
    "الرقم القومي للاعب",
    "الشهادة الصحية",
)
# Tla3bnyMatchEvent.event_type
TLA3BNY_EVENT_TYPE = (
    "goal",
    "assist",
    "yellow",
    "second_yellow",  # second bookable offence → results in a red
    "red",
    "substitution_in",
    "substitution_out",
    # Penalty-shootout takers (only used for the post-ET shootout, not spot-kicks
    # awarded during play — those are normal "goal" events).
    "penalty_scored",
    "penalty_missed",
    # A penalty in play that did not go in (a scored one is a "goal" with
    # is_penalty). penalty_outcome says how; keeper_id who saved it, if known.
    "missed_penalty",
)

# Honours a competition's organizer can award. Team titles go to a team; the
# rest go to a player. ``player_of_match`` is tied to a match, ``player_of_round``
# to a round label; the "team of the round" best-XI is its own model, not a type
# here. Stat awards (top scorer/assister) can be suggested from the analysis
# leaderboard, but the organizer always confirms the winner.
TLA3BNY_AWARD_TYPE = (
    "champion",          # team
    "runner_up",         # team
    "third_place",       # team
    "top_scorer",        # player (suggestable)
    "top_assister",      # player (suggestable)
    "best_player",       # player
    "best_goalkeeper",   # player
    "player_of_match",   # player, tied to a match
    "player_of_round",   # player, tied to a round label
    "best_coach",        # coach
    "coach_of_round",    # coach, tied to a round label
)
# Award types whose recipient is a team (everything else is a player or a coach).
TLA3BNY_TEAM_AWARD_TYPES = ("champion", "runner_up", "third_place")
# Award types whose recipient is a coach.
TLA3BNY_COACH_AWARD_TYPES = ("best_coach", "coach_of_round")

# Disciplinary actions an organizer records on the competition Punishments tab.
#   match_ban       — a player or coach barred from N matches (recorded + shown;
#                     the lineup builder soft-warns, it does not hard-block).
#   fine            — a financial penalty (EGP) on a player / coach / team; private
#                     (shown only to admins and the punished academy).
#   point_deduction — points docked from a team; feeds the standings deduction.
#   disqualification— a player / coach / team excluded from the competition; a
#                     HARD block (an excluded player can't be saved in a lineup).
# match_ban is also a hard block, but only for its ``matches`` count (served as the
# team's finished matches after the ban), then it lapses.
TLA3BNY_PUNISHMENT_TYPE = ("match_ban", "fine", "point_deduction", "disqualification")

# TeamCoach.role_ar — the seniority order for a team's technical staff; the head
# coach always leads however staff were added. Free text is still allowed;
# anything not listed sorts after these. A manual reorder (TeamCoach.sort_order)
# only breaks ties within the same role.
COACH_ROLE_ORDER = (
    "المدير الفني",
    "مدرب",
    "مدرب مساعد",
    "مدرب حراس مرمي",
    "اداري",
    "محلل اداء",
    "المعد النفسي",
    "طبيب",
    "اخصائي اصابات",
    "علاج طبيعي",
    "مدلك",
    "مدرب الاحمال",
    "اخصائي",
    "مسئول مهمات",
)
# Existing rows use variant wordings for roles already in the list above; rank
# them with their canonical equivalent instead of dumping them at the end.
COACH_ROLE_ALIASES = {
    # Former wording, renamed to "مدرب مساعد"; keep ranking any rows not yet migrated.
    "مساعد مدرب": "مدرب مساعد",
    "مدرب الحراس": "مدرب حراس مرمي",
    # Former wording, renamed to "مسئول مهمات"; keep ranking any rows not yet migrated.
    "عامل مهمات": "مسئول مهمات",
    "مسئول المهمات": "مسئول مهمات",
    "طبيب عظام": "طبيب",
    "محلل الاداء": "محلل اداء",
    "اخصائي الاصابات": "اخصائي اصابات",
}

COACH_ROLE_RANK = {role: i for i, role in enumerate(COACH_ROLE_ORDER)}
COACH_ROLE_RANK.update(
    {alias: COACH_ROLE_RANK[canonical] for alias, canonical in COACH_ROLE_ALIASES.items()}
)
UNRANKED_COACH_ROLE = len(COACH_ROLE_ORDER)


# ClubStaff.role_ar — the club's youth-sector posts, most senior first. Same
# rules as the coach order: seniority leads, free text sorts last, and a manual
# reorder (ClubStaff.sort_order) only breaks ties within the same role.
CLUB_STAFF_ROLE_ORDER = (
    "عضو مجلس الإدارة",
    "رئيس قطاع الناشئين",
    "نائب رئيس القطاع",
    "مشرف القطاع",
    "المدير الفني للقطاع",
    "المشرف الفني للقطاع",
    "المدير الاداري للقطاع",
    "مدير الكرة",
    "نائب رئيس جهاز الكرة",
    "مشرف الكرة",
    "مدير حراس المرمى بالقطاع",
    "مشرف حراس المرمى",
    "رئيس الجهاز الطبي",
    "طبيب القطاع",
    "مشرف العلاج الطبيعي",
    "اخصائي الفريق",
    "مخطط أحمال",
    "محلل أداء",
    "مسؤول شئون اللاعبين",
    "المدير المالي",
    "مدير عام النادي",
    "مدير رياضي",
    "مشرف النشاط الرياضي",
    "مدير التسويق بالقطاع",
    "المشرف العام علي الالعاب الجماعية",
)
CLUB_STAFF_ROLE_RANK = {role: i for i, role in enumerate(CLUB_STAFF_ROLE_ORDER)}
UNRANKED_CLUB_STAFF_ROLE = len(CLUB_STAFF_ROLE_ORDER)
