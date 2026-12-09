import type { HomeMatch, Match, Team } from '@/lib/types';

// Adapt the compact home match into the shapes MatchCard already renders.
export function toMatch(m: HomeMatch): Match {
  return {
    id: m.id, group: m.group, week: '', date: m.date, time: m.time,
    homeTeamId: m.homeTeam?.id ?? '', awayTeamId: m.awayTeam?.id ?? '',
    venue: m.venue, venueId: m.venueId, status: m.status, note: m.note,
    homeScore: m.homeScore, awayScore: m.awayScore,
    homePenalty: m.homePenalty, awayPenalty: m.awayPenalty,
    homeScorers: [], awayScorers: [], homeYc: [], awayYc: [], homeRc: [], awayRc: [],
    homeSub: [], awaySub: [], subs: [], homeSquad: [], awaySquad: [], stage: '', stageId: '',
  };
}
export function toTeam(t?: HomeMatch['homeTeam']): Team | undefined {
  return t ? { id: t.id, name: t.name, clubName: t.clubName, logo: t.logo, pointDeduction: 0 } : undefined;
}
