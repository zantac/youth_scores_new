import type { Match, Team, Standing, PlayerStat, TeamGoalStat, Localized, CompetitionData, StageInfo } from './types';

// ── Date ──────────────────────────────────────────────────────────────────────

export function todayStr(): string {
  const t = new Date();
  return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, '0')}-${String(t.getDate()).padStart(2, '0')}`;
}

export function formatMatchDate(dateStr: string, locale: string): string {
  if (!dateStr) return locale === 'ar' ? 'غير محدد' : 'TBD';
  try {
    // Build a *local* date from the Y-M-D parts. `new Date('2026-09-01')` parses
    // as UTC midnight, but toLocaleDateString below renders in the local zone —
    // so for users behind UTC the printed weekday/day would land one day early.
    const [y, mo, d] = dateStr.split('-').map(Number);
    const dt = new Date(y, (mo || 1) - 1, d || 1);
    const today = todayStr();
    const dayStr = (offset: number) => {
      const t = new Date(); t.setDate(t.getDate() + offset);
      return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, '0')}-${String(t.getDate()).padStart(2, '0')}`;
    };
    if (dateStr === today) return locale === 'ar' ? 'اليوم' : 'Today';
    if (dateStr === dayStr(1)) return locale === 'ar' ? 'غداً' : 'Tomorrow';
    if (dateStr === dayStr(-1)) return locale === 'ar' ? 'أمس' : 'Yesterday';
    return dt.toLocaleDateString(locale === 'ar' ? 'ar-EG' : 'en-US', { weekday: 'long', day: 'numeric', month: 'long' });
  } catch { return dateStr; }
}

/** "37 مباراة" / "37 matches", with the Arabic number agreement (مباراتان for
 *  two, مباريات for three to ten). */
export function matchCountLabel(n: number, locale: string): string {
  if (locale !== 'ar') return `${n} ${n === 1 ? 'match' : 'matches'}`;
  if (n === 1) return 'مباراة واحدة';
  if (n === 2) return 'مباراتان';
  if (n >= 3 && n <= 10) return `${n} مباريات`;
  return `${n} مباراة`;
}

export function formatNewsDate(dateStr: string, locale: string): string {
  try {
    return new Date(dateStr).toLocaleDateString(locale === 'ar' ? 'ar-EG' : 'en-US', { day: 'numeric', month: 'long', year: 'numeric' });
  } catch { return dateStr; }
}

export function isRecent(dateStr: string): boolean {
  try {
    const diff = Date.now() - new Date(dateStr).getTime();
    return diff < 2 * 24 * 60 * 60 * 1000;
  } catch { return false; }
}

export function countdownLabel(date: string, time: string, locale: string): string | null {
  if (!date) return null;  // no date yet (TBD) — nothing to count down to
  try {
    const [y, mo, d] = date.split('-').map(Number);
    const [h = 0, mi = 0] = (time || '').split(':').map(Number);
    const matchDt = new Date(y, mo - 1, d, h, mi);
    const now = new Date();
    if (matchDt <= now) return null;
    const diff = matchDt.getTime() - now.getTime();
    const isAr = locale === 'ar';
    // Calendar-day distance (not raw 24h periods) so a Friday match viewed on
    // Wednesday evening doesn't show "Tomorrow" just because <48h remain.
    const todayMidnight = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const matchMidnight = new Date(y, mo - 1, d);
    const calDays = Math.round((matchMidnight.getTime() - todayMidnight.getTime()) / 86400000);
    const hours = Math.floor(diff / 3600000);
    const mins = Math.floor(diff / 60000);
    if (calDays >= 2) return isAr ? `بعد ${calDays} أيام` : `in ${calDays}d`;
    if (calDays === 1) return isAr ? 'غداً' : 'Tomorrow';
    if (hours >= 1) return isAr ? `بعد ${hours}س` : `in ${hours}h`;
    if (mins >= 1) return isAr ? `بعد ${mins}د` : `in ${mins}m`;
    return isAr ? 'قريباً' : 'Soon';
  } catch { return null; }
}

// A fixture whose kickoff time isn't set yet. The backend stores a midnight
// (00:00) time to mean "date known, kick-off TBD", so treat that and an empty
// string alike. Shared by the home feed (these sort last in their day) and the
// match card (labelled instead of printing a misleading 00:00).
export function isKickoffTbd(time: string | undefined | null): boolean {
  return !time || time === '00:00';
}

// What to print where a kickoff time goes: the HH:MM, or a short TBD label when
// the time isn't known yet.
export function kickoffTimeLabel(time: string, locale: string): string {
  return isKickoffTbd(time) ? (locale === 'ar' ? 'الوقت غير محدد' : 'Time TBD') : time;
}

// ── Standings ─────────────────────────────────────────────────────────────────

export function calcStandings(matches: Match[], teams: Team[], groupId?: string): Standing[] {
  const map = new Map<string, Standing>();
  for (const t of teams) {
    if (groupId && groupKey(t.group) !== groupId) continue;
    map.set(t.id, {
      teamId: t.id, position: 0, played: 0, won: 0, drawn: 0, lost: 0,
      goalsFor: 0, goalsAgainst: 0, points: -t.pointDeduction,
      goalDiff: 0, pointDeduction: t.pointDeduction,
    });
  }

  // Pre-filter eligible matches — reused for H2H checks
  const eligible = matches.filter(m =>
    m.stage.toLowerCase() !== 'knockout' &&
    m.status.toLowerCase() === 'completed' &&
    m.homeScore != null && m.awayScore != null
  );

  for (const m of eligible) {
    const home = map.get(m.homeTeamId);
    const away = map.get(m.awayTeamId);
    if (!home && !away) continue;
    if (home) {
      home.played++; home.goalsFor += m.homeScore!; home.goalsAgainst += m.awayScore!;
      if (m.homeScore! > m.awayScore!) { home.won++; home.points += 3; }
      else if (m.homeScore === m.awayScore) { home.drawn++; home.points++; }
      else { home.lost++; }
    }
    if (away) {
      away.played++; away.goalsFor += m.awayScore!; away.goalsAgainst += m.homeScore!;
      if (m.awayScore! > m.homeScore!) { away.won++; away.points += 3; }
      else if (m.awayScore === m.homeScore) { away.drawn++; away.points++; }
      else { away.lost++; }
    }
  }

  // Primary sort by points
  const all = Array.from(map.values())
    .map(s => ({ ...s, goalDiff: s.goalsFor - s.goalsAgainst }));
  all.sort((a, b) => b.points - a.points);

  // Apply tiebreakers within each same-points group
  const result: Standing[] = [];
  let i = 0;
  while (i < all.length) {
    let j = i + 1;
    while (j < all.length && all[j].points === all[i].points) j++;
    const group = all.slice(i, j);
    if (group.length === 1) { result.push(group[0]); }
    else { result.push(..._breakTie(group, eligible)); }
    i = j;
  }

  result.forEach((s, idx) => { s.position = idx + 1; });
  return result;
}

function _breakTie(tied: Standing[], eligible: Match[]): Standing[] {
  const tiedIds = new Set(tied.map(s => s.teamId));
  const ids = [...tiedIds];

  // Matches played only between the tied teams
  const h2hMatches = eligible.filter(m =>
    tiedIds.has(m.homeTeamId) && tiedIds.has(m.awayTeamId)
  );

  // Condition: every pair must have played exactly 2 matches
  let allPlayedTwice = true;
  outer: for (let i = 0; i < ids.length; i++) {
    for (let j = i + 1; j < ids.length; j++) {
      const count = h2hMatches.filter(m =>
        (m.homeTeamId === ids[i] && m.awayTeamId === ids[j]) ||
        (m.homeTeamId === ids[j] && m.awayTeamId === ids[i])
      ).length;
      if (count !== 2) { allPlayedTwice = false; break outer; }
    }
  }

  if (!allPlayedTwice) {
    // Fallback: overall GD → overall GF
    return [...tied].sort((a, b) => (b.goalDiff - a.goalDiff) || (b.goalsFor - a.goalsFor));
  }

  // Build H2H mini-table
  const h2h = new Map<string, { points: number; goalsFor: number; goalsAgainst: number }>();
  for (const s of tied) h2h.set(s.teamId, { points: 0, goalsFor: 0, goalsAgainst: 0 });

  for (const m of h2hMatches) {
    const home = h2h.get(m.homeTeamId)!;
    const away = h2h.get(m.awayTeamId)!;
    home.goalsFor += m.homeScore!; home.goalsAgainst += m.awayScore!;
    away.goalsFor += m.awayScore!; away.goalsAgainst += m.homeScore!;
    if (m.homeScore! > m.awayScore!) { home.points += 3; }
    else if (m.homeScore === m.awayScore) { home.points++; away.points++; }
    else { away.points += 3; }
  }

  return [...tied].sort((a, b) => {
    const ha = h2h.get(a.teamId)!;
    const hb = h2h.get(b.teamId)!;
    return (
      (hb.points - ha.points) ||                                   // H2H points
      ((hb.goalsFor - hb.goalsAgainst) - (ha.goalsFor - ha.goalsAgainst)) || // H2H GD
      (b.goalDiff - a.goalDiff) ||                                 // Overall GD
      (b.goalsFor - a.goalsFor)                                    // Overall GF
    );
  });
}

export function standingsByGroup(matches: Match[], teams: Team[]): Map<string, Standing[]> {
  const groups = [...new Set(teams.map(t => groupKey(t.group)).filter(Boolean))].sort();
  if (groups.length === 0) return new Map([['', calcStandings(matches, teams)]]);
  return new Map(groups.map(g => [g, calcStandings(matches, teams, g)]));
}

export function teamForm(teamId: string, matches: Match[]): ('W' | 'D' | 'L')[] {
  return matches
    .filter(m => (m.homeTeamId === teamId || m.awayTeamId === teamId) &&
                  m.status.toLowerCase() === 'completed' &&
                  m.homeScore != null && m.awayScore != null)
    .sort((a, b) => b.date.localeCompare(a.date))
    .slice(0, 5)
    .map(m => {
      const isHome = m.homeTeamId === teamId;
      const gf = isHome ? m.homeScore! : m.awayScore!;
      const ga = isHome ? m.awayScore! : m.homeScore!;
      return gf > ga ? 'W' : gf === ga ? 'D' : 'L';
    });
}

// ── Stats ─────────────────────────────────────────────────────────────────────

export interface RoundGoals { round: string; goals: number; matches: number }

/** The round(s) with the most and the fewest goals. Only rounds that are fully
 *  played count (no match still to come or live; postponed and cancelled ones
 *  don't hold a round open), so a half-played round isn't called the lowest.
 *  Ties list every round. `low` is empty when it would repeat `top`. */
export function roundGoalExtremes<T extends { status: string; homeScore?: number | null; awayScore?: number | null }>(
  matches: T[],
  roundOf: (m: T) => string | null | undefined,
): { top: RoundGoals[]; low: RoundGoals[] } {
  const byRound = new Map<string, RoundGoals & { open: boolean }>();
  for (const m of matches) {
    const round = (roundOf(m) ?? '').trim();
    if (!round) continue;
    const r = byRound.get(round) ?? { round, goals: 0, matches: 0, open: false };
    byRound.set(round, r);
    const st = m.status.toLowerCase();
    if (st === 'completed' || st === 'finished') {
      if (m.homeScore == null || m.awayScore == null) continue;
      r.goals += m.homeScore + m.awayScore;
      r.matches++;
    } else if (st !== 'postponed' && st !== 'cancelled') {
      r.open = true;
    }
  }
  const done = [...byRound.values()].filter(r => !r.open && r.matches > 0)
    .map(({ round, goals, matches }) => ({ round, goals, matches }));
  if (!done.length) return { top: [], low: [] };
  const max = Math.max(...done.map(r => r.goals));
  const min = Math.min(...done.map(r => r.goals));
  return {
    top: done.filter(r => r.goals === max),
    low: min === max ? [] : done.filter(r => r.goals === min),
  };
}

/** "الجولة 3" for a bare number, the label itself otherwise ("ربع النهائي"). */
export function roundName(round: string, isAr: boolean): string {
  return /^\d+$/.test(round.trim()) ? `${isAr ? 'الجولة' : 'Round'} ${round.trim()}` : round;
}

const ASSIST_DELIMITERS = ['صناعة الاهداف', 'assists'];

function parseEventList(events: string[], teamId: string, teams: Team[], map: Map<string, PlayerStat>, forScorers: boolean) {
  const team = teams.find(t => t.id === teamId);
  if (!team) return;
  let inAssists = false;
  for (const entry of events) {
    const lower = entry.toLowerCase().trim();
    if (ASSIST_DELIMITERS.some(d => lower === d.toLowerCase())) { inAssists = true; continue; }
    if (forScorers && inAssists) continue;
    if (!forScorers && !inAssists) continue;
    const parts = entry.trim().split(/\s+/);
    let name = entry.trim(), count = 1;
    if (parts.length > 1) {
      const last = parseInt(parts[parts.length - 1].replace(/[()x×]/g, ''), 10);
      if (!isNaN(last)) { count = last; name = parts.slice(0, -1).join(' '); }
    }
    if (!name) continue;
    const key = `${teamId}:${name}`;
    const existing = map.get(key);
    if (existing) existing.count += count;
    else map.set(key, { name, teamId, teamName: team.name, count });
  }
}

/** Players level on goals: fewer matches first (the same goals in less time),
 *  then more goals + assists, then by name. tla3bny's board ranks the same way. */
export function topScorers(matches: Match[], teams: Team[]): PlayerStat[] {
  const map = new Map<string, PlayerStat>();
  const assists = new Map<string, PlayerStat>();
  // team:name → the matches he took part in. A scorer or assister counts as
  // having played even when the feed predates `home_played`.
  const played = new Map<string, Set<string>>();
  const mark = (teamId: string, names: string[], matchId: string) => {
    for (const n of names) {
      const k = `${teamId}:${n}`;
      let s = played.get(k);
      if (!s) played.set(k, s = new Set());
      s.add(matchId);
    }
  };
  for (const m of matches) {
    if (m.status.toLowerCase() !== 'completed') continue;
    for (const [list, teamId, who] of [
      [m.homeScorers, m.homeTeamId, m.homePlayed],
      [m.awayScorers, m.awayTeamId, m.awayPlayed],
    ] as const) {
      const goals = new Map<string, PlayerStat>();
      const assisted = new Map<string, PlayerStat>();
      parseEventList(list, teamId, teams, goals, true);
      parseEventList(list, teamId, teams, assisted, false);
      mark(teamId, [...goals.values(), ...assisted.values()].map(s => s.name), m.id);
      mark(teamId, who ?? [], m.id);
      for (const [k, s] of goals) {
        const e = map.get(k);
        if (e) e.count += s.count; else map.set(k, s);
      }
      for (const [k, s] of assisted) {
        const e = assists.get(k);
        if (e) e.count += s.count; else assists.set(k, s);
      }
    }
  }
  const key = (s: PlayerStat) => `${s.teamId}:${s.name}`;
  const apps = (s: PlayerStat) => played.get(key(s))?.size ?? 0;
  const ga = (s: PlayerStat) => s.count + (assists.get(key(s))?.count ?? 0);
  return [...map.values()].sort((a, b) =>
    (b.count - a.count) || (apps(a) - apps(b)) || (ga(b) - ga(a)) || a.name.localeCompare(b.name, 'ar'));
}

export function topAssisters(matches: Match[], teams: Team[]): PlayerStat[] {
  const map = new Map<string, PlayerStat>();
  for (const m of matches) {
    if (m.status.toLowerCase() !== 'completed') continue;
    parseEventList(m.homeScorers, m.homeTeamId, teams, map, false);
    parseEventList(m.awayScorers, m.awayTeamId, teams, map, false);
  }
  return [...map.values()].sort((a, b) => b.count - a.count);
}

// ── Penalties in play (shootout kicks are not counted) ───────────────────────

export interface PenaltyStat {
  name: string;
  teamId: string;
  teamName: string | Localized;
  scored: number;
  missed: number;
}

/** Each taker's scored / missed penalties: most scored first, then fewest
 *  missed, then by name. */
export function penaltyTakers(matches: Match[], teams: Team[]): PenaltyStat[] {
  const map = new Map<string, PenaltyStat>();
  const add = (names: string[] | undefined, teamId: string, key: 'scored' | 'missed') => {
    const team = teams.find(t => t.id === teamId);
    if (!team) return;
    for (const raw of names ?? []) {
      const name = raw.trim();
      if (!name) continue;
      const k = `${teamId}:${name}`;
      let s = map.get(k);
      if (!s) map.set(k, s = { name, teamId, teamName: team.name, scored: 0, missed: 0 });
      s[key]++;
    }
  };
  for (const m of matches) {
    if (m.status.toLowerCase() !== 'completed') continue;
    add(m.homePenScored, m.homeTeamId, 'scored');
    add(m.awayPenScored, m.awayTeamId, 'scored');
    add(m.homePenMissed, m.homeTeamId, 'missed');
    add(m.awayPenMissed, m.awayTeamId, 'missed');
  }
  return [...map.values()].sort((a, b) =>
    (b.scored - a.scored) || (a.missed - b.missed) || a.name.localeCompare(b.name, 'ar'));
}

/** Keepers by penalties saved in play. */
export function penaltySaves(matches: Match[], teams: Team[]): PlayerStat[] {
  const map = new Map<string, PlayerStat>();
  const add = (names: string[] | undefined, teamId: string) => {
    const team = teams.find(t => t.id === teamId);
    if (!team) return;
    for (const raw of names ?? []) {
      const name = raw.trim();
      if (!name) continue;
      const k = `${teamId}:${name}`;
      const e = map.get(k);
      if (e) e.count++;
      else map.set(k, { name, teamId, teamName: team.name, count: 1 });
    }
  };
  for (const m of matches) {
    if (m.status.toLowerCase() !== 'completed') continue;
    add(m.homePenSaves, m.homeTeamId);
    add(m.awayPenSaves, m.awayTeamId);
  }
  return [...map.values()].sort((a, b) => (b.count - a.count) || a.name.localeCompare(b.name, 'ar'));
}

/** All penalties in play in these matches, scored and missed. */
export function penaltyTotals(matches: Match[]): { scored: number; missed: number } {
  let scored = 0, missed = 0;
  for (const m of matches) {
    if (m.status.toLowerCase() !== 'completed') continue;
    scored += (m.homePenScored?.length ?? 0) + (m.awayPenScored?.length ?? 0);
    missed += (m.homePenMissed?.length ?? 0) + (m.awayPenMissed?.length ?? 0);
  }
  return { scored, missed };
}

export function cleanSheets(matches: Match[], teams: Team[]): PlayerStat[] {
  const map = new Map<string, PlayerStat>();
  for (const m of matches) {
    if (m.status.toLowerCase() !== 'completed' || m.homeScore == null || m.awayScore == null) continue;
    const record = (teamId: string) => {
      const team = teams.find(t => t.id === teamId);
      if (!team) return;
      const gks = team.players?.goalkeepers ?? [];
      if (gks.length === 0) {
        const k = teamId;
        const e = map.get(k);
        if (e) e.count++;
        else map.set(k, { name: localize(team.name, 'ar'), teamId, teamName: team.name, count: 1 });
      } else {
        for (const gk of gks) {
          const k = `${teamId}:${gk}`;
          const e = map.get(k);
          if (e) e.count++;
          else map.set(k, { name: gk, teamId, teamName: team.name, count: 1 });
        }
      }
    };
    if (m.awayScore === 0) record(m.homeTeamId);
    if (m.homeScore === 0) record(m.awayTeamId);
  }
  return [...map.values()].sort((a, b) => b.count - a.count);
}

export function yellowCards(matches: Match[], teams: Team[]): PlayerStat[] {
  const map = new Map<string, PlayerStat>();
  const count = (cards: string[], teamId: string) => {
    const team = teams.find(t => t.id === teamId);
    if (!team) return;
    for (const c of cards) {
      const name = c.trim();
      if (!name) continue;
      const k = `${teamId}:${name}`;
      const e = map.get(k);
      if (e) e.count++;
      else map.set(k, { name, teamId, teamName: team.name, count: 1 });
    }
  };
  for (const m of matches) { count(m.homeYc, m.homeTeamId); count(m.awayYc, m.awayTeamId); }
  return [...map.values()].sort((a, b) => b.count - a.count);
}

export function redCards(matches: Match[], teams: Team[]): PlayerStat[] {
  const map = new Map<string, PlayerStat>();
  const count = (cards: string[], teamId: string) => {
    const team = teams.find(t => t.id === teamId);
    if (!team) return;
    for (const c of cards) {
      const name = c.trim();
      if (!name) continue;
      const k = `${teamId}:${name}`;
      const e = map.get(k);
      if (e) e.count++;
      else map.set(k, { name, teamId, teamName: team.name, count: 1 });
    }
  };
  for (const m of matches) { count(m.homeRc, m.homeTeamId); count(m.awayRc, m.awayTeamId); }
  return [...map.values()].sort((a, b) => b.count - a.count);
}

export function teamGoalStats(matches: Match[], teams: Team[]): TeamGoalStat[] {
  const map = new Map<string, [number, number]>();
  for (const m of matches) {
    if (m.homeScore == null || m.awayScore == null) continue;
    const h = map.get(m.homeTeamId) ?? [0, 0]; h[0] += m.homeScore; h[1] += m.awayScore; map.set(m.homeTeamId, h);
    const a = map.get(m.awayTeamId) ?? [0, 0]; a[0] += m.awayScore; a[1] += m.homeScore; map.set(m.awayTeamId, a);
  }
  return [...map.entries()].map(([teamId, [gf, ga]]) => {
    const team = teams.find(t => t.id === teamId);
    return { teamId, teamName: team?.name ?? { ar: teamId, en: teamId }, goalsFor: gf, goalsAgainst: ga };
  });
}

export function splitScorers(raw: string[]): { goals: string[]; assists: string[] } {
  const goals: string[] = [], assists: string[] = [];
  let inAssists = false;
  for (const s of raw) {
    const lower = s.toLowerCase().trim();
    if (ASSIST_DELIMITERS.some(d => lower === d.toLowerCase())) { inAssists = true; continue; }
    if (inAssists) assists.push(s); else goals.push(s);
  }
  return { goals, assists };
}

// ── Locale ────────────────────────────────────────────────────────────────────

export function localize(val: string | { ar: string; en: string } | undefined | null, locale: string, fallback = ''): string {
  if (val == null) return fallback;
  if (typeof val === 'string') return val || fallback;
  return (locale === 'ar' ? (val.ar || val.en) : (val.en || val.ar)) || fallback;
}

// ── Roster grouping ─────────────────────────────────────────────────────────

// Roster players are shown in these position groups, in pitch order. A player
// is matched by their Arabic position (ى/ي tolerant), falling back to English.
export const POSITION_GROUPS = [
  { key: 'gk',  ar: 'حراس المرمي', en: 'Goalkeepers', matchAr: 'حارس مرمي', matchEn: 'goalkeeper' },
  { key: 'def', ar: 'المدافعون',   en: 'Defenders',   matchAr: 'مدافع',      matchEn: 'defender' },
  { key: 'mid', ar: 'لاعبو الوسط', en: 'Midfielders', matchAr: 'لاعب وسط',   matchEn: 'midfielder' },
  { key: 'fwd', ar: 'المهاجمون',   en: 'Forwards',    matchAr: 'مهاجم',       matchEn: 'forward' },
] as const;

const normArabic = (s?: string | null) => (s ?? '').trim().replace(/ى/g, 'ي');

/** The position group a player belongs to, or 'other' when unrecognised/empty. */
export function positionGroupKey(position: Localized | null | undefined): string {
  const ar = normArabic(position?.ar);
  const en = (position?.en ?? '').trim().toLowerCase();
  return POSITION_GROUPS.find(g => (ar && ar === g.matchAr) || (en && en === g.matchEn))?.key ?? 'other';
}

/**
 * Split a roster into position sections (keeper → attack), each sorted
 * alphabetically by name, dropping empty groups. Anything with an unknown or
 * missing position falls into a final "أخرى / Other" section so no one is hidden.
 */
export function groupRosterByPosition<T extends { name: Localized; position: Localized | null }>(
  roster: T[], locale: string,
): { label: string; players: T[] }[] {
  const isAr = locale === 'ar';
  const buckets: Record<string, T[]> = {};
  for (const p of roster) (buckets[positionGroupKey(p.position)] ??= []).push(p);
  const byName = (a: T, b: T) => localize(a.name, locale).localeCompare(localize(b.name, locale), 'ar');
  return [
    ...POSITION_GROUPS.map(g => ({ label: isAr ? g.ar : g.en, players: buckets[g.key] ?? [] })),
    { label: isAr ? 'أخرى' : 'Other', players: buckets['other'] ?? [] },
  ].filter(s => s.players.length > 0).map(s => ({ label: s.label, players: [...s.players].sort(byName) }));
}

/**
 * A team's name split into the club it is registered as and the name it plays
 * under, for the two-line form used in the standings and fixtures.
 *
 * Players register with the federation under the club, so the club leads and
 * the team's own name — an academy's branding, a sponsor — sits beneath it.
 * `alias` is null when the team does not override the club name, which is the
 * ordinary case, and then only one line is drawn.
 */
export function teamNameLines(
  team: { name: string | { ar: string; en: string }; clubName?: string | { ar: string; en: string } } | undefined,
  locale: string,
  fallback = '',
): { primary: string; alias: string | null } {
  const name = localize(team?.name, locale, fallback);
  const club = localize(team?.clubName, locale, '');
  if (!club || club === name) return { primary: name, alias: null };
  return { primary: club, alias: name };
}

/**
 * The same club + alias on one line — "Club (Alias)" — for the places that can
 * only draw a single string (share text, "vs" rows, a modal subtitle). Falls
 * back to just the club/display name when the team has no distinct alias.
 */
export function teamNameInline(
  team: { name: string | { ar: string; en: string }; clubName?: string | { ar: string; en: string } } | undefined,
  locale: string,
  fallback = '',
): string {
  const { primary, alias } = teamNameLines(team, locale, fallback);
  return alias ? `${primary} (${alias})` : primary;
}

export function groupKey(group: string | { ar: string; en: string } | undefined): string {
  if (!group) return '';
  if (typeof group === 'string') return group;
  return group.ar || group.en || '';
}

// Display name for a group. A short code («A», «1») gets the «Group»/«المجموعة»
// prefix; a name that already spells the group out is shown as-is. Mirrors the
// standings-table convention so headers read the same everywhere.
export function groupLabel(g: string, locale: string): string {
  if (!g) return '';
  return g.length <= 2 ? (locale === 'ar' ? `المجموعة ${g}` : `Group ${g}`) : g;
}

// Order a list of group names by a canonical order (the admin-set group order
// the standings follow), with any name not in that order pushed to the end and
// broken ties settled by name. Keeps every group-facing control — filters,
// headers — in the same sequence instead of a raw alphabetical sort.
export function sortGroups(names: string[], order: string[], locale = 'ar'): string[] {
  const rank = new Map(order.map((g, i) => [g, i]));
  return [...names].sort((a, b) =>
    ((rank.get(a) ?? Infinity) - (rank.get(b) ?? Infinity)) || a.localeCompare(b, locale));
}

// Group a match list by its group. Ordered by `order` (the canonical group
// order) when given, otherwise by the order groups first appear. Used to lay out
// matches under one group header instead of a per-card label.
export function matchesByGroup<T extends { group: string }>(list: T[], order?: string[]): [string, T[]][] {
  const map = new Map<string, T[]>();
  for (const m of list) (map.get(m.group) ?? map.set(m.group, []).get(m.group)!).push(m);
  const entries = [...map.entries()];
  if (order?.length) {
    const rank = new Map(order.map((g, i) => [g, i]));
    entries.sort((a, b) => (rank.get(a[0]) ?? Infinity) - (rank.get(b[0]) ?? Infinity));
  }
  return entries;
}

export function getCompName(comp: { name: string | { ar: string; en: string } }, locale: string): string {
  if (typeof comp.name === 'string') return comp.name;
  return locale === 'ar' ? (comp.name.ar || comp.name.en) : (comp.name.en || comp.name.ar);
}

type LocVal = string | { ar: string; en: string } | undefined | null;

/** Builds the competition page title in both languages so the heading can
 *  re-localize when the user toggles language (rather than freezing whatever
 *  locale was active at navigation time). */
export function buildCompTitle(name: LocVal, age: LocVal, sector: LocVal, sep = ' - '): { ar: string; en: string } {
  const build = (loc: string) =>
    [name, age, sector].map(v => (v ? localize(v, loc) : '')).filter(Boolean).join(sep);
  return { ar: build('ar'), en: build('en') };
}

// ── Safe external links ───────────────────────────────────────────────────────

/**
 * Allow only web-safe schemes for admin/user-supplied link fields before they
 * go into an <a href>. Blocks `javascript:`/`data:`/etc. (stored-XSS vectors).
 * Bare domains ("example.com/x") are upgraded to https. Anything else → undefined
 * so callers can drop the href entirely.
 */
export function safeUrl(u: string | null | undefined): string | undefined {
  if (!u) return undefined;
  const s = u.trim();
  if (!s) return undefined;
  if (/^(https?:|mailto:|tel:)/i.test(s)) return s;
  // Scheme-less but clearly a domain (has a dot, no control/scheme chars).
  if (/^[a-z0-9-]+(\.[a-z0-9-]+)+([/?#].*)?$/i.test(s)) return `https://${s}`;
  return undefined;
}

/**
 * Build a wa.me chat link from an ad's WhatsApp number and optional prefilled
 * message, so the admin only types a number + message instead of hand-crafting
 * the URL. The number keeps digits only (wa.me wants a full international number
 * like 201234567890, no "+"); the message is URL-encoded into ?text=. Returns
 * undefined when there's no number.
 */
export function waAdLink(number?: string | null, text?: string | null): string | undefined {
  const n = (number || '').replace(/\D/g, '');
  if (!n) return undefined;
  const t = (text || '').trim();
  return t ? `https://wa.me/${n}?text=${encodeURIComponent(t)}` : `https://wa.me/${n}`;
}

/** Whether a URL opens a WhatsApp chat (wa.me / whatsapp.com) — e.g. one built by
 *  the ad link builder, which may carry a ?text= prefilled message. Lets the
 *  fullscreen ad's WhatsApp button reuse that link (with its message) instead of
 *  a bare number. */
export function isWhatsAppUrl(url?: string | null): boolean {
  if (!url) return false;
  const u = url.toLowerCase();
  return u.includes('wa.me/') || u.includes('whatsapp.com/');
}

// ── Cloudinary delivery optimization ────────────────────────────────────────

/**
 * Rewrite a Cloudinary delivery URL to request an auto-optimized variant by
 * inserting transformation flags after "/image/upload/": f_auto (best format the
 * browser supports), q_auto (auto quality) and, when given, a width cap with
 * c_limit (shrinks large originals, never upscales). Typically cuts delivered
 * bytes 30–60% — which directly stretches Cloudinary's bandwidth-metered free
 * plan. A no-op for non-Cloudinary URLs, or ones that already carry these flags,
 * so it is safe to wrap any <img src>.
 */
export function cloudinaryUrl(src: string | undefined | null, width?: number): string {
  if (!src) return '';
  const marker = '/image/upload/';
  const at = src.indexOf(marker);
  if (at === -1 || !src.includes('res.cloudinary.com')) return src;
  const firstSeg = src.slice(at + marker.length).split('/')[0];
  if (/(^|,)(f_auto|q_auto)(,|$)/.test(firstSeg)) return src;  // already optimized
  const flags = width ? `f_auto,q_auto,w_${width},c_limit` : 'f_auto,q_auto';
  return `${src.slice(0, at + marker.length)}${flags}/${src.slice(at + marker.length)}`;
}

/**
 * Whether an ad is still live: no expiry, or an expiry of today (Cairo) or later,
 * so it runs through the whole of its last day, as the server decides it. An
 * unparseable date is treated as non-expiring (fail open) rather than silently
 * dropping the ad.
 */
export function adNotExpired(expireDate: string | undefined, now: Date = new Date()): boolean {
  const day = /^\d{4}-\d{2}-\d{2}/.exec(expireDate ?? '')?.[0];
  if (!day) return true;
  // en-CA formats as YYYY-MM-DD, which compares correctly as text.
  return day >= new Intl.DateTimeFormat('en-CA', { timeZone: 'Africa/Cairo' }).format(now);
}

/** Whether an ad runs today (Cairo): started and not yet ended. The server only
 *  sends running ads, but a cached config can hold one that has since ended — or
 *  that the admin scheduled for later. */
export function adIsLive(ad: { start_date?: string; expire_date?: string }, now: Date = new Date()): boolean {
  const start = /^\d{4}-\d{2}-\d{2}/.exec(ad.start_date ?? '')?.[0];
  if (start && start > new Intl.DateTimeFormat('en-CA', { timeZone: 'Africa/Cairo' }).format(now)) return false;
  return adNotExpired(ad.expire_date, now);
}

// ── Stage tabs ───────────────────────────────────────────────────────────────
// A competition whose groups span several stages (say ten first-stage groups,
// then four in the second) gets a tab per stage on its Matches, Standings, Teams
// and Stats tabs, since group names repeat across stages and a later stage at
// the bottom of a long list goes unseen. One stage, or no groups: no tabs.

/** Whether the competition's group tables span more than one stage. */
export function hasStageTabs(data: CompetitionData): boolean {
  return new Set((data.standings ?? []).map(b => b.stage?.id).filter(Boolean)).size > 1;
}

/** The stages that hold any of `stageIds`, in stage order; [] without stage tabs. */
export function stageTabs(data: CompetitionData, stageIds: Iterable<string>): StageInfo[] {
  if (!hasStageTabs(data)) return [];
  const ids = new Set(stageIds);
  return [...(data.stages ?? [])].filter(s => ids.has(s.id)).sort((a, b) => a.order - b.order);
}

/** The stage to open on: the latest one with a fixture, as that is the one
 *  being played. */
export function currentStageId(tabs: StageInfo[], matches: Match[]): string | null {
  const withMatches = new Set(matches.map(m => m.stageId));
  return [...tabs].reverse().find(s => withMatches.has(s.id))?.id ?? tabs[0]?.id ?? null;
}

export function stageLabel(s: StageInfo, locale: string): string {
  return localize(s.name, locale, '') || `${locale === 'ar' ? 'المرحلة' : 'Stage'} ${s.order}`;
}


// Fold text for a forgiving search: Arabic letter variants admins type either
// way (أ/إ/آ → ا, ى → ي, ة → ه), diacritics and tatweel dropped, Latin lowercased.
export function foldSearch(s: string): string {
  return s.toLowerCase()
    .replace(/[\u064B-\u0652\u0640]/g, '')
    .replace(/[أإآ]/g, 'ا').replace(/ى/g, 'ي').replace(/ة/g, 'ه')
    .replace(/\s+/g, ' ').trim();
}
