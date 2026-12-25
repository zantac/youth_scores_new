import { DEFAULT_AD_SETTINGS } from './types';
import type { AdSettings, ConfigData, CompetitionData, Match, MatchSub, Team, Players, AgeGroup, Sector, Competition, Season, Localized, HomeMatch, StandingsBlock, StageInfo, KoSide, KoTree } from './types';

import { deviceId } from './deviceId';

// Default to a same-origin (relative) API: the Flask backend serves this site,
// so /api/... resolves to whatever host the browser is on (Railway temp domain,
// youthscores.org, etc.). Set NEXT_PUBLIC_CONFIG_URL only to point at a
// different origin.
const CONFIG_URL = process.env.NEXT_PUBLIC_CONFIG_URL ?? '/api/config';

// The aggregate match feed lives on the same backend as the config endpoint.
// Empty string when CONFIG_URL is relative → fetches stay same-origin.
const API_ORIGIN = CONFIG_URL.replace(/\/api\/config\/?$/, '');

/** Absolute (dev) or same-origin (prod) URL of a competition's data blob — the
 *  `url` the /competition page fetches. Built from API_ORIGIN, NOT the browser
 *  origin, so it hits the backend even when the app is served from another port. */
export const competitionDataUrl = (id: number | string) =>
  `${API_ORIGIN}/api/competitions/${id}/data`;

// ── First-party ad analytics (fire-and-forget) ───────────────────────────────
export const apiAdImpression = (id: number, placement?: string) => adEvent(id, 'impression', placement);
export const apiAdClick      = (id: number, placement?: string) => adEvent(id, 'click', placement);

async function adEvent(id: number, kind: 'impression' | 'click', placement?: string) {
  if (!id) return;
  try {
    await fetch(`${API_ORIGIN}/api/ads/${id}/${kind}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // The device id lets the server drop this browser's repeat events.
      body: JSON.stringify({ platform: 'web', device_id: deviceId(), ...(placement ? { placement } : {}) }),
      keepalive: true, // survive the navigation a click triggers
    });
  } catch { /* analytics must never disrupt the user */ }
}

// ── Parsers ───────────────────────────────────────────────────────────────────

function parseLocalized(raw: unknown): string | Localized | undefined {
  if (raw == null) return undefined;
  if (typeof raw === 'object' && !Array.isArray(raw)) {
    const obj = raw as Record<string, string>;
    return { ar: obj.ar ?? '', en: obj.en ?? '' };
  }
  if (typeof raw === 'string' && raw) return raw;
  return undefined;
}

function parseList(raw: unknown): string[] {
  if (!raw) return [];
  if (Array.isArray(raw)) return raw.map(e => String(e ?? '')).filter(Boolean);
  if (typeof raw === 'string' && raw) return [raw];
  return [];
}

/** Substitutions as structured rows. Absent from older data, which only carries
 *  the `home_sub`/`away_sub` strings; an empty list falls back to those. */
function parseSubs(raw: unknown): MatchSub[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap(e => {
    if (!e || typeof e !== 'object') return [];
    const o = e as Record<string, unknown>;
    const into = String(o.in ?? ''), out = String(o.out ?? '');
    if (!into && !out) return [];
    return [{
      side: o.side === 'away' ? 'away' as const : 'home' as const,
      in: into, out,
      minute: typeof o.minute === 'number' ? o.minute : null,
    }];
  });
}

function parseInt2(v: unknown): number | undefined {
  if (typeof v === 'number') return v;
  if (v == null) return undefined;
  const n = parseInt(String(v), 10);
  return isNaN(n) ? undefined : n;
}

function parseMatch(j: Record<string, unknown>): Match {
  return {
    id:          String(j.match_id ?? ''),
    group:       String(j.group ?? ''),
    week:        String(j.week ?? ''),
    date:        String(j.date ?? ''),
    time:        String(j.time ?? ''),
    homeTeamId:  String(j.home_team_id ?? ''),
    awayTeamId:  String(j.away_team_id ?? ''),
    venue:       String(j.venue ?? ''),
    venueId:     j.venue_id ? String(j.venue_id) : undefined,
    status:      String(j.status ?? ''),
    note:        j.note ? String(j.note) : undefined,
    homeScore:   parseInt2(j.home_score),
    awayScore:   parseInt2(j.away_score),
    homeScorers: parseList(j.home_scorers),
    awayScorers: parseList(j.away_scorers),
    homePenalty: parseInt2(j.home_penalty),
    awayPenalty: parseInt2(j.away_penalty),
    homeYc:      parseList(j.home_yc),
    awayYc:      parseList(j.away_yc),
    homeRc:      parseList(j.home_rc),
    awayRc:      parseList(j.away_rc),
    homePenScored: parseList(j.home_pen_scored),
    awayPenScored: parseList(j.away_pen_scored),
    homePenMissed: parseList(j.home_pen_missed),
    awayPenMissed: parseList(j.away_pen_missed),
    homePenSaves:  parseList(j.home_pen_saves),
    awayPenSaves:  parseList(j.away_pen_saves),
    homeSub:     parseList(j.home_sub),
    awaySub:     parseList(j.away_sub),
    subs:        parseSubs(j.subs),
    homeSquad:   parseList(j.home_squade),
    awaySquad:   parseList(j.away_squade),
    homePlayed:  parseList(j.home_played),
    awayPlayed:  parseList(j.away_played),
    stage:       String(j.stage ?? ''),
    stageId:     String(j.stage_id ?? ''),
  };
}

function parsePlayers(j: Record<string, unknown>): Players {
  return {
    coach:       parseList(j.coach),
    goalkeepers: parseList(j.goalkeepers),
    defenders:   parseList(j.defenders),
    midfielders: parseList(j.midfielders),
    attackers:   parseList(j.attackers),
  };
}

function parseStaff(raw: unknown): Team['staff'] {
  if (!Array.isArray(raw)) return undefined;
  return raw
    .filter((s): s is Record<string, unknown> => typeof s === 'object' && s !== null)
    .map(s => ({
      id: Number(s.id ?? 0),
      name: (parseLocalized(s.name) as Localized) ?? { ar: '', en: '' },
      role: (parseLocalized(s.role) as Localized) ?? null,
      current: Boolean(s.current),
    }));
}

function parseRoster(raw: unknown): Team['roster'] {
  if (!Array.isArray(raw)) return undefined;
  return raw
    .filter((r): r is Record<string, unknown> => typeof r === 'object' && r !== null)
    .map(r => ({
      id: Number(r.id ?? 0),
      name: (parseLocalized(r.name) as Localized) ?? { ar: '', en: '' },
      photo: typeof r.photo === 'string' && r.photo ? r.photo : null,
      shirt: r.shirt != null ? Number(r.shirt) : null,
      position: (parseLocalized(r.position) as Localized) ?? null,
      birthYear: Number(r.birth_year ?? 0),
      current: Boolean(r.current),
    }));
}

function parseTeam(j: Record<string, unknown>): Team {
  return {
    id:             String(j.team_id ?? ''),
    clubId:         j.club_id != null ? Number(j.club_id) : undefined,
    group:          parseLocalized(j.group),
    stageGroups:    (Array.isArray(j.stage_groups) ? j.stage_groups : [])
                      .filter((g: unknown): g is Record<string, unknown> => typeof g === 'object' && g !== null)
                      .map((g: Record<string, unknown>) => {
                        const n = parseLocalized(g.group);
                        return { stageId: String(g.stage_id ?? ''), group: (typeof n === 'string' ? n : n?.ar || n?.en || '').trim() };
                      }),
    name:           parseLocalized(j.name) ?? '',
    logo:           j.logo ? String(j.logo) : undefined,
    field:          j.field ? String(j.field) : undefined,
    fieldurl:       j.fieldurl ? String(j.fieldurl) : undefined,
    clubName:       parseLocalized(j.club_name),
    shortName:      typeof j.short_name === 'object' && j.short_name
                      ? (parseLocalized(j.short_name) as Localized) : undefined,
    city:           parseLocalized(j.city),
    information:    j.information ? String(j.information) : undefined,
    players:        j.players && typeof j.players === 'object'
                      ? parsePlayers(j.players as Record<string, unknown>)
                      : undefined,
    staff:          parseStaff(j.staff),
    roster:         parseRoster(j.roster),
    pointDeduction: parseInt(String(j.point_deduction ?? '0'), 10) || 0,
  };
}

function parseSectors(raw: unknown, urlRaw: unknown): Sector[] {
  const sectors: Sector[] = [];
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    const obj = raw as Record<string, unknown>;
    const arNames = parseList(obj.ar);
    const enNames = parseList(obj.en);
    const urls = parseList(urlRaw);
    for (let i = 0; i < urls.length; i++) {
      if (!urls[i]) continue;
      sectors.push({
        name: { ar: arNames[i] ?? '', en: enNames[i] ?? '' },
        url: urls[i],
      });
    }
  } else if (Array.isArray(raw)) {
    const urls = parseList(urlRaw);
    for (let i = 0; i < raw.length; i++) {
      const name = String(raw[i] ?? '');
      const url = urls[i] ?? '';
      if (name && url) sectors.push({ name: { ar: name, en: name }, url });
    }
  }
  return sectors;
}

function parseAgeGroup(j: Record<string, unknown>): AgeGroup {
  const sectorRaw = j.sector;
  const urlRaw = j.matchesurl;
  const sectors = parseSectors(sectorRaw, urlRaw);

  let directUrl: string | undefined;
  if (sectors.length === 0) {
    if (typeof urlRaw === 'string' && urlRaw) directUrl = urlRaw;
    else if (Array.isArray(urlRaw) && urlRaw[0]) directUrl = String(urlRaw[0]);
  }

  return {
    age: String(j.age ?? ''),
    ageName: (parseLocalized(j.age_name) as Localized) ?? undefined,
    matchDays: Array.isArray(j.match_days) ? j.match_days.map(Number) : undefined,
    directMatchesUrl: directUrl,
    sectors,
  };
}

function parseCompetition(j: Record<string, unknown>): Competition {
  const nameRaw = j.name;
  let name: { ar: string; en: string };
  if (nameRaw && typeof nameRaw === 'object' && !Array.isArray(nameRaw)) {
    const obj = nameRaw as Record<string, string>;
    name = { ar: obj.ar ?? '', en: obj.en ?? '' };
  } else {
    const s = String(nameRaw ?? '');
    name = { ar: s, en: s };
  }
  return {
    id: String(j.competition_id ?? ''),
    name,
    ages: (Array.isArray(j.ages) ? j.ages : [])
      .filter((a): a is Record<string, unknown> => typeof a === 'object' && a !== null)
      .map(parseAgeGroup),
  };
}

// ── Fetch ─────────────────────────────────────────────────────────────────────

// A fetch that skips the browser cache. The server keeps serving its own short
// cache (seconds) unless the request comes from a signed-in admin, so an admin
// who has the panel open in this tab sees their edit at once. The token goes
// only to our own API, never to another host.
function freshInit(url: string): RequestInit {
  const init: RequestInit = { cache: 'no-store' };
  try {
    const token = typeof window !== 'undefined' ? sessionStorage.getItem('ys_admin_token') : null;
    const base = typeof window !== 'undefined' ? window.location.href : undefined;
    if (token && new URL(url, base).origin === new URL(API_ORIGIN || '/', base).origin) {
      init.headers = { Authorization: `Bearer ${token}` };
    }
  } catch { /* no storage or a bad URL: a plain no-store fetch */ }
  return init;
}

// `fresh` bypasses the browser HTTP cache — used by the on-focus / news-page
// refresh so an edited news or venue shows without waiting out the cache TTL.
export async function fetchConfig(opts?: { fresh?: boolean }): Promise<ConfigData> {
  const cached = { next: { revalidate: 300 } } as RequestInit;
  const cfgRes = await fetch(CONFIG_URL, opts?.fresh ? freshInit(CONFIG_URL) : cached);
  if (!cfgRes.ok) throw new Error(`config fetch failed: ${cfgRes.status}`);
  const cfgJson = await cfgRes.json();
  const dataUrl: string = cfgJson.latestDataUrl;
  const dataRes = await fetch(dataUrl, opts?.fresh ? freshInit(dataUrl) : cached);
  if (!dataRes.ok) throw new Error(`data fetch failed: ${dataRes.status}`);
  const data = await dataRes.json();

  return {
    seasons: (Array.isArray(data.seasons) ? data.seasons : [])
      .filter((s: unknown): s is Record<string, unknown> => typeof s === 'object' && s !== null)
      .map((s: Record<string, unknown>) => ({
        name: parseLocalized(s.season) ?? '',
        competitions: (Array.isArray(s.competitions) ? s.competitions : [])
          .filter((c: unknown): c is Record<string, unknown> => typeof c === 'object' && c !== null)
          .map(parseCompetition),
      } as Season)),
    venues: (Array.isArray(data.venues) ? data.venues : [])
      .filter((v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null)
      .map((v: Record<string, unknown>) => ({
        venue_id: String(v.venue_id ?? ''),
        name: parseLocalized(v.name) ?? '',
        url: v.url ? String(v.url) : undefined,
        matches: typeof v.matches === 'number' ? v.matches : undefined,
        // Booking contact: the venues list shows a "contact the booking
        // manager" hint when a venue has one.
        manager_name: v.manager_name ? String(v.manager_name) : null,
        whatsapp_url: v.whatsapp_url ? String(v.whatsapp_url) : null,
      })),
    news: (Array.isArray(data.news) ? data.news : [])
      .filter((n: unknown): n is Record<string, unknown> => typeof n === 'object' && n !== null)
      .map((n: Record<string, unknown>) => ({
        // Carry the id through: the /news page puts it in the URL (?id=) so a
        // shared link reopens this exact item, and a news-notification deep-link
        // (/news?id=<id>) matches on it. Dropping it broke both.
        id:      Number.isFinite(Number(n.id)) ? Number(n.id) : undefined,
        date:    String(n.date ?? ''),
        title:   parseLocalized(n.title) ?? '',
        image:   n.image ? String(n.image) : undefined,
        details: parseLocalized(n.details),
        images:  parseList(n.images).filter(s => s.startsWith('http')),
      }))
      .sort((a: {date: string}, b: {date: string}) => b.date.localeCompare(a.date)),
    ads: (Array.isArray(data.Ads) ? data.Ads : [])
      .filter((a: unknown): a is Record<string, unknown> => typeof a === 'object' && a !== null)
      .map((a: Record<string, unknown>) => ({
        id:               Number(a.id ?? 0),
        name:             String(a.name ?? ''),
        image:            a.image            ? String(a.image)            : undefined,
        youtube_video:    a.youtube_video    ? String(a.youtube_video)    : undefined,
        facebook_link:    a.facebook_link    ? String(a.facebook_link)    : undefined,
        mobile_number:    a.mobile_number    ? String(a.mobile_number)    : undefined,
        whatsapp_number:  a.whatsapp_number  ? String(a.whatsapp_number)  : undefined,
        location:         a.location         ? String(a.location)         : undefined,
        location_url:     a.location_url     ? String(a.location_url)     : undefined,
        link:             a.link             ? String(a.link)             : undefined,
        weight:           Number(a.weight ?? 1),
        placement:        a.placement        ? String(a.placement)        : 'interstitial',
        feed_position:    a.feed_position != null ? Number(a.feed_position) : undefined,
        feed_repeat:      a.feed_repeat    != null ? Number(a.feed_repeat)  : undefined,
        format:           a.format           ? String(a.format)           : undefined,
        start_date:       a.start_date       ? String(a.start_date)       : undefined,
        expire_date:      a.expire_date      ? String(a.expire_date)      : undefined,
      })),
    ad_settings: parseAdSettings(data.ad_settings),
    app_version: data.app_version,
  };
}

// Whole non-negative numbers only; anything else keeps the default.
function parseAdSettings(raw: unknown): AdSettings {
  const o = (typeof raw === 'object' && raw !== null ? raw : {}) as Record<string, unknown>;
  const n = (v: unknown, d: number) => {
    const x = Number(v);
    return v != null && Number.isInteger(x) && x >= 0 ? x : d;
  };
  return {
    interstitial_gap_minutes: n(o.interstitial_gap_minutes, DEFAULT_AD_SETTINGS.interstitial_gap_minutes),
    countdown_seconds:        n(o.countdown_seconds, DEFAULT_AD_SETTINGS.countdown_seconds),
  };
}

function parseHomeMatch(j: Record<string, unknown>): HomeMatch {
  const comp = (j.competition ?? {}) as Record<string, unknown>;
  const parseTeam = (raw: unknown) => {
    if (!raw || typeof raw !== 'object') return undefined;
    const t = raw as Record<string, unknown>;
    return {
      id: String(t.id ?? ''),
      name: parseLocalized(t.name) ?? String(t.id ?? ''),
      clubName: parseLocalized(t.club_name),
      logo: t.logo ? String(t.logo) : undefined,
    };
  };
  return {
    id:          String(j.id ?? ''),
    date:        String(j.date ?? ''),
    time:        String(j.time ?? ''),
    status:      String(j.status ?? ''),
    group:       String(j.group ?? ''),
    stageName:   (parseLocalized(j.stage_name) as Localized) ?? null,
    venue:       String(j.venue ?? ''),
    venueId:     j.venue_id ? String(j.venue_id) : undefined,
    note:        j.note ? String(j.note) : undefined,
    homeScore:   parseInt2(j.home_score),
    awayScore:   parseInt2(j.away_score),
    homePenalty: parseInt2(j.home_penalty),
    awayPenalty: parseInt2(j.away_penalty),
    competition: {
      id:      Number(comp.id ?? 0),
      code:    String(comp.code ?? ''),
      name:    (parseLocalized(comp.name) as Localized) ?? { ar: '', en: '' },
      age:     String(comp.age ?? ''),
      ageName: (parseLocalized(comp.age_name) as Localized) ?? null,
      sector:  (parseLocalized(comp.sector) as Localized) ?? null,
      title:   (parseLocalized(comp.title) as Localized) ?? { ar: '', en: '' },
      dataUrl: String(comp.data_url ?? ''),
    },
    homeTeam: parseTeam(j.home_team),
    awayTeam: parseTeam(j.away_team),
  };
}

export interface MatchQuery {
  from?: string;      // YYYY-MM-DD, inclusive
  to?: string;        // YYYY-MM-DD, inclusive
  order?: 'asc' | 'desc';
  limit?: number;
}

export async function fetchAllMatches(query: MatchQuery = {}): Promise<HomeMatch[]> {
  const p = new URLSearchParams();
  if (query.from)  p.set('from', query.from);
  if (query.to)    p.set('to', query.to);
  if (query.order) p.set('order', query.order);
  p.set('limit', String(query.limit ?? 300));
  const res = await fetch(`${API_ORIGIN}/api/matches?${p.toString()}`, { cache: 'no-store' });
  if (!res.ok) throw new Error(`matches fetch failed: ${res.status}`);
  const j = await res.json();
  return (Array.isArray(j.matches) ? j.matches : [])
    .filter((m: unknown): m is Record<string, unknown> => typeof m === 'object' && m !== null)
    .map(parseHomeMatch);
}

// A malformed 200 body (broken backend, truncated JSON, wrong shape) must not
// crash the consuming view. Return the parsed object only when it really is a
// non-array object; otherwise null, which every entity view already renders as
// "not found" instead of throwing on a nested field access.
async function jsonObject(res: Response): Promise<Record<string, unknown> | null> {
  const j = await res.json().catch(() => null);
  return j && typeof j === 'object' && !Array.isArray(j) ? (j as Record<string, unknown>) : null;
}

export async function fetchMatchFull(id: string | number) {
  const res = await fetch(`${API_ORIGIN}/api/matches/${id}`, { cache: 'no-store' });
  if (!res.ok) return null;
  return (await jsonObject(res)) as import('./types').MatchFull | null;
}

export async function fetchPlayer(id: string | number) {
  const res = await fetch(`${API_ORIGIN}/api/players/${id}`, { cache: 'no-store' });
  if (!res.ok) return null;
  return (await jsonObject(res)) as import('./types').PlayerFull | null;
}

export async function fetchCoach(id: string | number) {
  const res = await fetch(`${API_ORIGIN}/api/coaches/${id}`, { cache: 'no-store' });
  if (!res.ok) return null;
  return (await jsonObject(res)) as import('./types').CoachFull | null;
}

export async function fetchVenue(id: string | number): Promise<import('./types').VenuePublic | null> {
  const res = await fetch(`${API_ORIGIN}/api/venues/${id}`, { cache: 'no-store' });
  if (!res.ok) return null;
  const j = await jsonObject(res);
  if (!j) return null;
  const rows = Array.isArray(j.matches) ? j.matches : [];
  return {
    ...(j as unknown as import('./types').VenuePublic),
    competitions: Array.isArray(j.competitions) ? j.competitions : [],
    matches: rows
      .filter((m: unknown): m is Record<string, unknown> => typeof m === 'object' && m !== null)
      .map(parseHomeMatch),
  };
}

export async function fetchClub(id: string | number) {
  const res = await fetch(`${API_ORIGIN}/api/clubs/${id}`, { cache: 'no-store' });
  if (!res.ok) return null;
  return (await jsonObject(res)) as import('./types').ClubPublic | null;
}

export async function fetchSearch(q: string): Promise<import('./types').SearchResults> {
  const empty = { venues: [], clubs: [], players: [], coaches: [] };
  const term = q.trim();
  if (term.length < 2) return empty;
  const res = await fetch(`${API_ORIGIN}/api/search?q=${encodeURIComponent(term)}`, { cache: 'no-store' });
  if (!res.ok) return empty;
  // Guarantee three arrays: SearchOverlay reads .length / .map directly, so a
  // null or wrong-typed key from a broken backend would crash the overlay.
  const j = await jsonObject(res);
  const arr = (v: unknown) => (Array.isArray(v) ? v : []);
  return j
    ? { venues: arr(j.venues), clubs: arr(j.clubs), players: arr(j.players), coaches: arr(j.coaches) } as import('./types').SearchResults
    : empty;
}

export async function fetchClubs() {
  const res = await fetch(`${API_ORIGIN}/api/clubs`, { next: { revalidate: 300 } });
  if (!res.ok) return [];
  const j = await res.json();
  return (j.clubs ?? []) as import('./types').ClubListItem[];
}

export async function fetchTeam(id: string | number, seasonId?: string | number | null) {
  const q = seasonId ? `?season_id=${seasonId}` : '';
  const res = await fetch(`${API_ORIGIN}/api/teams/${id}${q}`, { cache: 'no-store' });
  if (!res.ok) return null;
  return (await jsonObject(res)) as import('./types').TeamPublic | null;
}

// A group table's stage, which tells apart same-named groups of two stages.
function parseStage(raw: unknown): StandingsBlock['stage'] {
  if (typeof raw !== 'object' || raw === null) return null;
  const s = raw as Record<string, unknown>;
  if (s.id == null) return null;
  return {
    id: String(s.id),
    name: (parseLocalized(s.name) as Localized) ?? { ar: '', en: '' },
    order: Number(s.order ?? 0),
  };
}

function parseStandings(raw: unknown): CompetitionData['standings'] {
  if (!Array.isArray(raw)) return undefined;
  return raw
    .filter((b): b is Record<string, unknown> => typeof b === 'object' && b !== null)
    .map(b => ({
      group: (parseLocalized(b.group) as Localized) ?? null,
      stage: parseStage(b.stage),
      rows: (Array.isArray(b.rows) ? b.rows : [])
        .filter((r: unknown): r is Record<string, unknown> => typeof r === 'object' && r !== null)
        .map((r: Record<string, unknown>) => ({
          teamId: String(r.team_id ?? ''),
          position: Number(r.position ?? 0),
          played: Number(r.played ?? 0),
          won: Number(r.won ?? 0),
          drawn: Number(r.drawn ?? 0),
          lost: Number(r.lost ?? 0),
          goalsFor: Number(r.goals_for ?? 0),
          goalsAgainst: Number(r.goals_against ?? 0),
          points: Number(r.points ?? 0),
          goalDiff: Number(r.goal_diff ?? 0),
          pointDeduction: Number(r.point_deduction ?? 0),
        })),
    }));
}

// `fresh` bypasses the browser HTTP cache — used by the competition page's live
// poll so a score edit shows within the poll interval, not after the cache TTL.
export async function fetchCompetition(url: string, opts?: { fresh?: boolean }): Promise<CompetitionData> {
  const res = await fetch(url, opts?.fresh ? freshInit(url) : { next: { revalidate: 120 } });
  if (!res.ok) throw new Error(`competition fetch failed: ${res.status}`);
  const j = await res.json();
  const meta = j.competition as { id?: number; title?: Localized } | undefined;
  return {
    competition: meta && meta.id != null
      ? { id: Number(meta.id), title: (meta.title ?? { ar: '', en: '' }) as Localized }
      : undefined,
    matches: (Array.isArray(j.matches) ? j.matches : [])
      .filter((m: unknown): m is Record<string, unknown> => typeof m === 'object' && m !== null)
      .map(parseMatch),
    teams: (Array.isArray(j.teams) ? j.teams : [])
      .filter((t: unknown): t is Record<string, unknown> => typeof t === 'object' && t !== null)
      .map(parseTeam),
    venues: parseList(j.venues),
    standings: parseStandings(j.standings),
    stages: (Array.isArray(j.stages) ? j.stages : []).map(parseStage).filter((s: StageInfo | null): s is StageInfo => s != null),
    knockout: parseKnockout(j.knockout),
  };
}

// The knockout trees. Team ids stay strings like everywhere else in the feed.
function parseKnockout(raw: unknown): KoTree[] {
  if (!Array.isArray(raw)) return [];
  const obj = (v: unknown) => (typeof v === 'object' && v !== null ? v as Record<string, unknown> : {});
  const side = (v: unknown): KoSide => {
    const s = obj(v);
    return {
      team: s.team != null ? String(s.team) : null,
      from: s.from != null ? Number(s.from) : undefined,
      takes: s.takes === 'loser' ? 'loser' : s.from != null ? 'winner' : undefined,
    };
  };
  return raw.map(obj).map(t => ({
    stageId: String(t.stage_id ?? ''),
    rounds: (Array.isArray(t.rounds) ? t.rounds : []).map(obj).map(r => ({
      round: Number(r.round ?? 0),
      name: (parseLocalized(r.name) as Localized) ?? { ar: '', en: '' },
    })),
    ties: (Array.isArray(t.ties) ? t.ties : []).map(obj).map(x => {
      const sc = x.score ? obj(x.score) : null;
      return {
        number: Number(x.number ?? 0),
        round: Number(x.round ?? 0),
        slot: Number(x.slot ?? 0),
        legs: Number(x.legs ?? 1),
        thirdPlace: Boolean(x.third_place),
        a: side(x.a),
        b: side(x.b),
        score: sc ? {
          a: Number(sc.a ?? 0), b: Number(sc.b ?? 0),
          aPens: sc.a_pens != null ? Number(sc.a_pens) : null,
          bPens: sc.b_pens != null ? Number(sc.b_pens) : null,
        } : null,
        winner: x.winner != null ? String(x.winner) : null,
        matches: (Array.isArray(x.matches) ? x.matches : []).map(obj)
          .map(m => ({ id: String(m.id ?? ''), leg: Number(m.leg ?? 1) })),
      };
    }),
  })).filter(t => t.ties.length > 0);
}
