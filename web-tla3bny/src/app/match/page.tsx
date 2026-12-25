'use client';
import { Suspense, useEffect, useRef, useState, useCallback } from 'react';
import { useSearchParams, useRouter } from 'next/navigation';
import Link from 'next/link';
import {
  TApiError, tMatch, tMatchLineups, tUpdateMatch, tDeleteMatch, tEnterResult, tSetPlayerOfMatch,
  tCompTeams, tRoster, tCompetition, tCompetitionCoaches, tSetMatchTimer,
  mediaUrl, T_BASE,
  type TMatch, type TLineup, type TLineupSlot, type TMatchEvent, type TCompPlayer, type TCompAge, type TCoachPool,
} from '@/lib/tla3bnyApi';
import { slotBase } from '@/lib/tla3bnyFormations';
import { useTla3bnyAuth } from '@/context/Tla3bnyAuthContext';
import PitchView, { type SlotView } from '@/components/tla3bny/PitchView';
import MatchTimer from '@/components/tla3bny/MatchTimer';
import Spinner from '@/components/ui/Spinner';
import { Card, Field, inputCls, PrimaryButton, ErrorNote, EmptyState, LogoAvatar, useTT, useName } from '@/components/tla3bny/kit';

// ── draft auto-save ───────────────────────────────────────────────────────────
const draftKey = (matchId: number) => `draft_result_match_${matchId}`;

interface ResultDraft {
  home_score: string;
  away_score: string;
  events: TMatchEvent[];
  saved_at: string;
}

function saveDraft(matchId: number, home: string, away: string, events: TMatchEvent[]) {
  try {
    localStorage.setItem(draftKey(matchId), JSON.stringify({
      home_score: home, away_score: away, events,
      saved_at: new Date().toISOString(),
    } satisfies ResultDraft));
  } catch { /* storage full — ignore */ }
}

function clearDraft(matchId: number) {
  try { localStorage.removeItem(draftKey(matchId)); } catch {}
}

function loadDraft(matchId: number): ResultDraft | null {
  try {
    const raw = localStorage.getItem(draftKey(matchId));
    if (!raw) return null;
    const d = JSON.parse(raw) as ResultDraft;
    // Discard drafts older than 24 hours.
    if (Date.now() - new Date(d.saved_at).getTime() > 86_400_000) {
      clearDraft(matchId);
      return null;
    }
    return d;
  } catch { return null; }
}

function fmtDraftTime(iso: string) {
  try { return new Date(iso).toLocaleTimeString('ar', { hour: '2-digit', minute: '2-digit' }); }
  catch { return ''; }
}

// ── helpers ───────────────────────────────────────────────────────────────────
type EvType = TMatchEvent['event_type'];
const EV_ICON: Record<string, string> = {
  goal: '⚽', assist: '🅰️', yellow: '🟨', second_yellow: '🟨🟥', red: '🟥',
  substitution_in: '🔺', substitution_out: '🔻',
  penalty_scored: '✅', penalty_missed: '❌', missed_penalty: '❌',
};
const EV_LABEL_AR: Record<string, [string, string]> = {
  goal: ['هدف', 'Goal'], assist: ['صناعة', 'Assist'],
  yellow: ['بطاقة صفراء', 'Yellow card'],
  second_yellow: ['صفراء ثانية (طرد)', 'Second yellow (red)'],
  red: ['بطاقة حمراء', 'Red card'],
  substitution_in: ['دخول', 'Sub in'], substitution_out: ['خروج', 'Sub out'],
  penalty_scored: ['ضربة جزاء مسجّلة', 'Penalty scored'],
  penalty_missed: ['ضربة جزاء مُضاعة', 'Penalty missed'],
  missed_penalty: ['ضربة جزاء ضائعة', 'Missed penalty'],
};

/** Derive the "decisive" score label for display. Penalty score takes precedence. */
function matchScoreLabel(m: TMatch) {
  if (m.home_score_pen != null && m.away_score_pen != null)
    return { home: m.home_score_pen, away: m.away_score_pen };
  if (m.home_score_et != null && m.away_score_et != null)
    return { home: m.home_score_et, away: m.away_score_et };
  return { home: m.home_score, away: m.away_score };
}

const goals      = (evs: TMatchEvent[]) => evs.filter(e => e.event_type === 'goal');

/**
 * Pair each goal with its assist (goal id → assist).
 *
 * An assist saved with its goal's id (`related_event_id`) belongs to that goal.
 * Older assists were saved without it; each of those goes to the closest goal
 * of the same team entered before it (the form always saves an assist right
 * after its goal), and failing that to a goal with the same minute. Every
 * assist is used once — matching on team + minute alone gave every goal with
 * no minute (or the same minute) the first assist.
 */
function pairAssists(evs: TMatchEvent[]): Map<number, TMatchEvent> {
  const out = new Map<number, TMatchEvent>();
  const byId = [...evs].sort((a, b) => a.id - b.id);
  const goalList = byId.filter(e => e.event_type === 'goal');
  const goalIds = new Set(goalList.map(g => g.id));
  const loose: TMatchEvent[] = [];
  for (const a of byId) {
    if (a.event_type !== 'assist') continue;
    const gid = a.related_event_id;
    if (gid != null && goalIds.has(gid) && !out.has(gid)) out.set(gid, a);
    else loose.push(a);
  }
  const fits = (g: TMatchEvent, a: TMatchEvent) =>
    !out.has(g.id) && !g.is_own_goal && g.team_id === a.team_id;
  const unplaced: TMatchEvent[] = [];
  for (const a of loose) {
    const before = goalList.filter(g => g.id < a.id && fits(g, a));
    const g = before[before.length - 1];
    if (g) out.set(g.id, a); else unplaced.push(a);
  }
  for (const a of unplaced) {
    const g = goalList.find(x => fits(x, a) && x.minute === a.minute && x.is_extra_time === a.is_extra_time);
    if (g) out.set(g.id, a);
  }
  return out;
}

function teamLabel(
  m: TMatch, teamId: number,
  nm?: (a?: string | null, b?: string | null) => string,
) {
  const home = nm ? nm(m.home_team_name, m.home_team_name_en) : m.home_team_name;
  const away = nm ? nm(m.away_team_name, m.away_team_name_en) : m.away_team_name;
  return teamId === m.home_team_id ? home : away;
}

/** Just the first token of a (usually Arabic) full name — shown under the pitch
 *  photos where horizontal space is tight. */
const firstName = (n?: string | null) => (n ?? '').trim().split(/\s+/)[0] ?? '';

/** First two tokens (first + second name) — keeps event rows from overflowing
 *  on small screens while staying unambiguous. */
const shortName = (n?: string | null) => (n ?? '').trim().split(/\s+/).slice(0, 2).join(' ');

// ── ── ── PUBLIC TABS ── ── ──

// One player tile used in the sheet/cards view.
function PlayerCard({ slot, small = false }: { slot: TLineupSlot; small?: boolean }) {
  const url = mediaUrl(slot.photo_path);
  const initials = (slot.player_name ?? '?').trim().slice(0, 2).toUpperCase();
  const aspect = small ? 'aspect-square' : 'aspect-[3/4]';
  const textSize = small ? 'text-xl' : 'text-2xl';
  const birthYear = slot.player_dob ? slot.player_dob.slice(0, 4) : null;

  const inner = (
    <div className="flex flex-col items-center gap-1 text-center">
      {url ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={url} alt={slot.player_name ?? ''} className={`w-full ${aspect} object-cover object-top rounded-xl border border-bdr`} />
      ) : (
        <div className={`w-full ${aspect} rounded-xl bg-gradient-to-br from-aqua/30 to-cardBg2 border border-bdr grid place-items-center`}>
          <span className={`${textSize} font-extrabold text-aqua`}>{initials}</span>
        </div>
      )}
      <span className="text-xs font-bold text-text leading-tight line-clamp-2">{slot.player_name}</span>
      <span className="flex items-center gap-1.5 text-[10px] font-bold text-teal">
        {!slot.is_substitute && slot.position_slot && <span>{slotBase(slot.position_slot)}</span>}
        {birthYear && <span className="text-hint">🎂 {birthYear}</span>}
      </span>
    </div>
  );

  return slot.player_id ? (
    <Link href={`/player?id=${slot.player_id}`}>{inner}</Link>
  ) : <div>{inner}</div>;
}

// Card/sheet view: photo grid for match-day identity verification.
function SheetView({ m, lineups, canDownload = false, onDownload, downloading = false }: {
  m: TMatch; lineups: TLineup[]; canDownload?: boolean;
  onDownload?: () => void; downloading?: boolean;
}) {
  const tt = useTT();
  const nm = useName();
  const hasAnyPlayers = lineups.some(l => l.slots.some(s => s.player_id != null));
  return (
    <div className="space-y-8">
      {canDownload && hasAnyPlayers && onDownload && (
        <div>
          <button onClick={onDownload} disabled={downloading}
            className="flex items-center gap-2 text-sm font-bold text-aqua border border-aqua/40 rounded-lg px-3 py-2 hover:bg-aqua/10 disabled:opacity-50">
            ⬇️ {downloading ? tt('جارٍ التحضير…', 'Preparing…') : tt('تحميل الكروت (PDF)', 'Download cards (PDF)')}
          </button>
          <p className="text-[11px] text-hint mt-1">
            {tt('اطبع أو احفظ الكروت كـ PDF لمراجعة اللاعبين قبل المباراة بدون إنترنت.',
                'Print or save the cards as a PDF to check players before the match — no internet needed.')}
          </p>
        </div>
      )}
      {[m.home_team_id, m.away_team_id].map(tid => {
        const l = lineups.find(x => x.team_id === tid);
        const name = teamLabel(m, tid, nm);
        if (!l || l.slots.every(s => s.player_id == null)) {
          return (
            <p key={tid} className="text-hint text-sm text-center py-4">
              {name} — {tt('لا تشكيلة', 'No lineup')}
            </p>
          );
        }
        const starters = l.slots.filter(s => !s.is_substitute && s.player_id != null);
        const subs     = l.slots.filter(s =>  s.is_substitute && s.player_id != null);
        return (
          <div key={tid}>
            <div className="flex items-baseline gap-2 mb-3">
              <h3 className="font-black text-text">{l.team_name ?? name}</h3>
              {l.formation && <span className="text-xs text-teal font-bold">{l.formation}</span>}
            </div>
            <div className="grid grid-cols-3 sm:grid-cols-4 gap-2">
              {starters.map(s => <PlayerCard key={s.id} slot={s} />)}
            </div>
            {subs.length > 0 && (
              <>
                <p className="text-[11px] font-bold text-teal mt-5 mb-2">{tt('البدلاء', 'Substitutes')}</p>
                <div className="grid grid-cols-4 sm:grid-cols-5 gap-2">
                  {subs.map(s => <PlayerCard key={s.id} slot={s} small />)}
                </div>
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}

// One player on the printable (Save-as-PDF) sheet. Explicit light colours: the
// app is dark-themed, but the print sheet is black-on-white.
function PrintCard({ slot }: { slot: TLineupSlot }) {
  const url = mediaUrl(slot.photo_path);
  const year = slot.player_dob ? slot.player_dob.slice(0, 4) : null;
  const meta = [slot.position_slot ? slotBase(slot.position_slot) : null, year ? `🎂 ${year}` : null]
    .filter(Boolean).join(' · ');
  return (
    <div className="text-center border border-black/20 rounded p-1 break-inside-avoid">
      {url ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={url} alt="" className="w-full aspect-[3/4] object-cover object-top rounded" />
      ) : (
        <div className="w-full aspect-[3/4] rounded bg-gray-200 grid place-items-center text-gray-500 text-base font-bold">
          {(slot.player_name ?? '?').trim().slice(0, 2).toUpperCase()}
        </div>
      )}
      <div className="text-[10px] font-bold leading-tight mt-0.5">{slot.player_name}</div>
      {meta && <div className="text-[9px] text-gray-600">{meta}</div>}
    </div>
  );
}

// The off-screen sheet the print CSS reveals. Mounted ON DEMAND only while
// printing (never kept resident), so the full-size photos are decoded just for
// the print window and released afterwards — keeping them always mounted used
// to exhaust the per-tab image memory on mobile Safari / in-app WebViews and
// blank the page. On mount it waits for every photo to decode, then opens the
// print dialog; the parent unmounts it again on `afterprint`.
function PrintableCards({ m, lineups, nm }: {
  m: TMatch; lineups: TLineup[]; nm: (a?: string | null, e?: string | null) => string;
}) {
  const rootRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let cancelled = false;
    const root = rootRef.current;
    if (!root) return;
    const imgs = Array.from(root.querySelectorAll('img'));
    // Resolve (never reject) per image so one broken photo can't block the PDF.
    const ready = Promise.all(imgs.map(img =>
      img.complete
        ? img.decode().catch(() => {})
        : new Promise<void>(res => {
            img.onload = () => img.decode().then(() => res()).catch(() => res());
            img.onerror = () => res();
          })
    ));
    // Backstop: a hung network image must never block the dialog forever.
    const timeout = new Promise<void>(res => setTimeout(res, 4000));
    Promise.race([ready, timeout]).then(() => {
      if (!cancelled) window.print();
    });
    return () => { cancelled = true; };
  }, []);
  const header = [m.competition_name, m.age_category, m.round, m.date, m.time].filter(Boolean).join(' · ');
  return (
    <div id="print-cards" ref={rootRef} className="absolute -left-[10000px] top-0 w-full bg-white text-black p-4">
      <h1 className="text-lg font-black text-center">
        {teamLabel(m, m.home_team_id, nm)} × {teamLabel(m, m.away_team_id, nm)}
      </h1>
      {header && <p className="text-center text-xs text-gray-600 mb-4">{header}</p>}
      {[m.home_team_id, m.away_team_id].map(tid => {
        const l = lineups.find(x => x.team_id === tid);
        const starters = (l?.slots ?? []).filter(s => !s.is_substitute && s.player_id != null);
        const subs = (l?.slots ?? []).filter(s => s.is_substitute && s.player_id != null);
        if (starters.length === 0 && subs.length === 0) return null;
        return (
          <div key={tid} className="mb-6 break-inside-avoid">
            <h2 className="font-black border-b border-black/40 pb-1 mb-2">
              {l?.team_name ?? teamLabel(m, tid, nm)}{l?.formation ? ` · ${l.formation}` : ''}
            </h2>
            <div className="grid grid-cols-5 gap-2">
              {starters.map(s => <PrintCard key={s.id} slot={s} />)}
            </div>
            {subs.length > 0 && (
              <>
                <p className="text-xs font-bold mt-3 mb-1">البدلاء / Substitutes</p>
                <div className="grid grid-cols-6 gap-2">
                  {subs.map(s => <PrintCard key={s.id} slot={s} />)}
                </div>
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}

// Lineup tab: per-team pitch view, plus a cards view (organizer-only).
function LineupTab({ m, lineups, canEdit, view, onView, canViewCards = false, canDownload = false, onDownload, downloading = false }: {
  m: TMatch; lineups: TLineup[]; canEdit: (id: number) => boolean;
  view: 'pitch' | 'cards'; onView: (v: 'pitch' | 'cards') => void;
  canViewCards?: boolean; canDownload?: boolean;
  onDownload?: () => void; downloading?: boolean;
}) {
  const tt = useTT();
  const nm = useName();
  const hasLineups = lineups.some(l => l.slots.some(s => s.player_id != null));
  // The cards view (match-day photo check) is for organizers only; everyone
  // else always sees the pitch, whatever the URL asks for.
  const effectiveView = canViewCards ? view : 'pitch';
  // The pitch shows one team at a time, chosen via the team sub-tabs.
  const [pitchTeam, setPitchTeam] = useState<number>(m.home_team_id);

  const renderTeamPitch = (tid: number) => {
    const l = lineups.find(x => x.team_id === tid);
    if (!l) {
      return canEdit(tid) ? (
        <Link href={`/lineup?match=${m.id}&team=${tid}`}
          className="flex items-center justify-between bg-cardBg border border-dashed border-aqua/40 rounded-2xl px-4 py-4 hover:bg-aqua/5 transition-colors">
          <div>
            <p className="font-bold text-text text-sm">{teamLabel(m, tid, nm)}</p>
            <p className="text-hint text-xs mt-0.5">{tt('لا تشكيلة بعد', 'No lineup yet')}</p>
          </div>
          <span className="text-aqua text-sm font-bold">{tt('إضافة التشكيلة ←', 'Add lineup →')}</span>
        </Link>
      ) : (
        <div className="flex items-center justify-between bg-cardBg border border-bdr rounded-2xl px-4 py-3 opacity-50">
          <p className="font-bold text-text text-sm">{teamLabel(m, tid)}</p>
          <span className="text-hint text-xs">{tt('لا تشكيلة بعد', 'No lineup yet')}</span>
        </div>
      );
    }
    const filled: Record<string, SlotView> = {};
    l.slots.filter(s => !s.is_substitute && s.position_slot).forEach(s => {
      // Pass the full name; PitchView shows the first two words under the circle.
      filled[s.position_slot!] = { playerId: s.player_id, playerName: s.player_name, photoPath: s.photo_path };
    });
    const subs = l.slots.filter(s => s.is_substitute && s.player_id != null);
    const unpositioned = l.slots.filter(s => !s.is_substitute && !s.position_slot && s.player_id != null);
    const hasFormation = l.formation && Object.keys(filled).length > 0;
    return (
      <Card className="overflow-hidden">
        <div className="flex items-center justify-between px-4 pt-4 pb-2">
          <div>
            <p className="font-black text-text">{l.team_name}</p>
            {l.formation && <p className="text-[11px] text-teal">{l.formation}</p>}
          </div>
          {canEdit(tid) && (
            <Link href={`/lineup?match=${m.id}&team=${tid}`}
              className="text-xs font-bold text-aqua border border-aqua/40 rounded-lg px-3 py-1">
              {tt('تعديل', 'Edit')}
            </Link>
          )}
        </div>
        {hasFormation ? (
          <div className="max-w-sm mx-auto px-2 pb-2">
            <PitchView formation={l.formation} filled={filled} size={62} />
          </div>
        ) : unpositioned.length > 0 ? (
          <div className="px-4 pb-3">
            <p className="text-[11px] text-teal font-bold mb-2">{tt('الأساسيون', 'Starters')}</p>
            <div className="flex flex-col gap-1.5">
              {unpositioned.map(s => (
                <Link key={s.id} href={`/player?id=${s.player_id}`} className="flex items-center gap-2 w-fit group">
                  <LogoAvatar src={s.photo_path} name={s.player_name} size={36} />
                  <span className="text-xs font-bold text-text group-hover:text-aqua">{firstName(s.player_name)}</span>
                </Link>
              ))}
            </div>
          </div>
        ) : (
          <div className="max-w-sm mx-auto px-2 pb-2">
            <PitchView formation={l.formation} filled={filled} size={62} />
          </div>
        )}
        {l.head_coach && (
          <div className="border-t border-bdr/50 px-4 py-3">
            <p className="text-[11px] text-teal font-bold mb-2">{tt('المدير الفني', 'Head coach')}</p>
            <Link href={`/coach?id=${l.head_coach.id}`} className="flex items-center gap-2 w-fit group">
              <LogoAvatar src={l.head_coach.photo_path} name={l.head_coach.name} size={36} />
              <div className="min-w-0">
                <p className="text-xs font-bold text-text group-hover:text-aqua truncate">{nm(l.head_coach.name, l.head_coach.name_en)}</p>
                {l.head_coach.role_ar && <p className="text-[10px] text-hint truncate">{l.head_coach.role_ar}</p>}
              </div>
            </Link>
          </div>
        )}
        {subs.length > 0 && (
          <div className="border-t border-bdr/50 px-4 py-3">
            <p className="text-[11px] text-teal font-bold mb-2">{tt('البدلاء', 'Substitutes')}</p>
            <div className="flex flex-col gap-1.5">
              {subs.map(s => (
                <Link key={s.id} href={`/player?id=${s.player_id}`} className="flex items-center gap-2 w-fit group">
                  <LogoAvatar src={s.photo_path} name={s.player_name} size={36} />
                  <span className="text-xs font-bold text-text group-hover:text-aqua">{s.player_name}</span>
                </Link>
              ))}
            </div>
          </div>
        )}
      </Card>
    );
  };

  return (
    <div className="space-y-4">
      {hasLineups && canViewCards && (
        <div className="flex items-center gap-1 bg-darkBg/60 border border-bdr/50 rounded-xl p-1 w-fit">
          {(['pitch', 'cards'] as const).map(v => (
            <button key={v} onClick={() => onView(v)}
              className={`px-3 py-1 rounded-lg text-xs font-bold transition-all ${effectiveView === v ? 'bg-cardBg text-aqua shadow-sm' : 'text-teal hover:text-text'}`}>
              {v === 'pitch' ? tt('الملعب', 'Pitch') : tt('🪪 بطاقات', '🪪 Cards')}
            </button>
          ))}
        </div>
      )}

      {effectiveView === 'cards' ? (
        <SheetView m={m} lineups={lineups} canDownload={canDownload} onDownload={onDownload} downloading={downloading} />
      ) : (
        <div className="space-y-4">
          {/* Team sub-tabs — one team's pitch at a time. */}
          <div className="flex items-center gap-1 bg-darkBg/60 border border-bdr/50 rounded-xl p-1">
            {[m.home_team_id, m.away_team_id].map(tid => (
              <button key={tid} onClick={() => setPitchTeam(tid)}
                className={`flex-1 px-3 py-1.5 rounded-lg text-xs font-bold truncate transition-all ${pitchTeam === tid ? 'bg-cardBg text-aqua shadow-sm' : 'text-teal hover:text-text'}`}>
                {teamLabel(m, tid, nm)}
              </button>
            ))}
          </div>
          {renderTeamPitch(pitchTeam)}
        </div>
      )}
    </div>
  );
}


/** Unified event timeline — goals (with assist), cards, subs, penalties. */
function EventsTab({ m }: { m: TMatch }) {
  const tt = useTT();
  const nm = useName();
  const evs = m.events ?? [];
  if (evs.length === 0) return <EmptyState icon="⚽" text={tt('لا أحداث بعد', 'No events yet')} />;

  // phase: 0 = regular time, 1 = extra time, 2 = penalty shootout.
  type Entry = {
    id: number; minute: number | null; phase: number; order: number; isHome: boolean;
    icon: string; iconCls: string; main: string; playerId: number | null; sub?: string;
  };

  // Pre-pair secondary events (assist → goal, sub-out → sub-in) up front, so the
  // pairing is independent of the order events arrive in — otherwise a sub-out
  // seen before its sub-in would be dropped and only one name would show.
  const consumed = new Set<number>();
  const assistFor = pairAssists(evs);
  assistFor.forEach(a => consumed.add(a.id));
  const outFor = new Map<number, typeof evs[number]>();
  for (const e of evs) {
    if (e.event_type === 'substitution_in') {
      const o = evs.find(x => x.event_type === 'substitution_out' && x.id !== e.id
        && (x.id === e.related_event_id || (x.team_id === e.team_id && x.minute === e.minute))
        && !consumed.has(x.id));
      if (o) { outFor.set(e.id, o); consumed.add(o.id); }
    }
  }

  // A card may go to a coach instead of a player.
  const cardName = (e: typeof evs[number]) =>
    shortName(e.coach_id != null ? nm(e.coach_name, e.coach_name_en) : e.player_name) || '—';
  const coachTag = (e: typeof evs[number]) => e.coach_id != null ? tt('مدرب', 'Coach') : undefined;

  const entries: Entry[] = [];
  for (const e of evs) {
    if (consumed.has(e.id) || e.event_type === 'assist' || e.event_type === 'substitution_out') continue;
    const isHome = e.team_id === m.home_team_id;
    const isPen = e.event_type === 'penalty_scored' || e.event_type === 'penalty_missed';
    const phase = isPen ? 2 : (e.is_extra_time ? 1 : 0);
    const order = isPen ? (e.kick_order ?? 0) : (e.minute ?? 0);
    const base = { id: e.id, minute: e.minute, phase, order, isHome, playerId: e.player_id };

    if (e.event_type === 'goal') {
      const assist = assistFor.get(e.id);
      const tags = [
        e.is_own_goal && tt('عكسي', 'OG'),
        e.is_penalty && tt('ركلة جزاء', 'pen'),
        assist && `🅰️ ${shortName(assist.player_name)}`,
      ].filter(Boolean).join(' · ');
      entries.push({ ...base, icon: '⚽', iconCls: 'bg-gold/15 text-gold', main: shortName(e.player_name) || '—', sub: tags || undefined });
    } else if (e.event_type === 'yellow') {
      entries.push({ ...base, icon: '🟨', iconCls: 'bg-gold/15 text-gold', main: cardName(e), sub: coachTag(e) });
    } else if (e.event_type === 'second_yellow') {
      entries.push({ ...base, icon: '🟨🟥', iconCls: 'bg-loss/10 text-loss', main: cardName(e), sub: [tt('صفراء ثانية', '2nd yellow'), coachTag(e)].filter(Boolean).join(' · ') });
    } else if (e.event_type === 'red') {
      entries.push({ ...base, icon: '🟥', iconCls: 'bg-loss/15 text-loss', main: cardName(e), sub: coachTag(e) });
    } else if (e.event_type === 'substitution_in') {
      const out = outFor.get(e.id);
      entries.push({
        ...base, icon: '🔁', iconCls: 'bg-win/15 text-win',
        main: `⬆ ${shortName(e.player_name) || '—'}`,
        sub: out ? `⬇ ${shortName(out.player_name)}` : undefined,
      });
    } else if (e.event_type === 'penalty_scored') {
      entries.push({ ...base, icon: '✅', iconCls: 'bg-win/15 text-win', main: shortName(e.player_name) || '—', sub: e.kick_order != null ? `#${e.kick_order}${e.is_winning_kick ? ' ★' : ''}` : undefined });
    } else if (e.event_type === 'penalty_missed') {
      entries.push({ ...base, icon: '❌', iconCls: 'bg-loss/15 text-loss', main: shortName(e.player_name) || '—', sub: e.kick_order != null ? `#${e.kick_order}` : undefined });
    } else if (e.event_type === 'missed_penalty') {
      // A penalty in play that did not go in — shown in its minute, not with
      // the shootout.
      const how = e.penalty_outcome === 'off_target'
        ? tt('خارج المرمى', 'off target')
        : (e.keeper_name ? `🧤 ${shortName(nm(e.keeper_name, e.keeper_name_en ?? null))}` : tt('تصدّى لها الحارس', 'saved'));
      entries.push({ ...base, icon: '❌', iconCls: 'bg-loss/15 text-loss', main: shortName(e.player_name) || '—', sub: `${tt('ضربة جزاء ضائعة', 'missed pen')} · ${how}` });
    }
  }

  // Phases stack newest-first: penalties, then extra time, then regular time.
  // The shootout reads chronologically (kick 1 → n); play reads newest-first.
  const phases = [
    { phase: 2, ar: 'ركلات الترجيح', en: 'Penalty shootout', asc: true },
    { phase: 1, ar: 'الوقت الإضافي', en: 'Extra time', asc: false },
    { phase: 0, ar: 'الوقت الأصلي', en: 'Regular time', asc: false },
  ];
  const hasExtra = entries.some(e => e.phase !== 0);

  return (
    <div className="space-y-3">
      {phases.map(g => {
        const rows = entries.filter(e => e.phase === g.phase)
          .sort((a, b) => g.asc ? a.order - b.order : b.order - a.order);
        if (rows.length === 0) return null;
        return (
          <div key={g.phase}>
            {hasExtra && (
              <div className="flex items-center gap-2 my-2">
                <div className="flex-1 h-px bg-bdr" />
                <span className="text-[11px] font-black text-teal">{tt(g.ar, g.en)}</span>
                <div className="flex-1 h-px bg-bdr" />
              </div>
            )}
            <div className="relative">
              <div className="absolute top-0 bottom-0 left-1/2 -translate-x-1/2 w-px bg-gradient-to-b from-bdr to-transparent" />
              {rows.map(e => (
                <div key={e.id} className="grid grid-cols-[1fr_44px_1fr] items-center gap-2 py-1.5">
                  <div className={e.isHome ? 'col-start-1' : 'col-start-3'}>
                    <div className={`flex items-center gap-2 bg-cardBg border border-bdr rounded-xl px-3 py-2 ${e.isHome ? 'flex-row-reverse text-start' : ''}`}>
                      <span className={`w-6 h-6 rounded-lg grid place-items-center text-xs flex-shrink-0 ${e.iconCls}`}>{e.icon}</span>
                      <div className="min-w-0">
                        {e.playerId
                          ? <Link href={`/player?id=${e.playerId}`} className="text-text text-xs font-bold truncate hover:text-aqua block">{e.main}</Link>
                          : <p className="text-text text-xs font-bold truncate">{e.main}</p>}
                        {e.sub && <p className="text-hint text-[10px] truncate">{e.sub}</p>}
                      </div>
                    </div>
                  </div>
                  <span className="col-start-2 justify-self-center text-hint text-[11px] font-bold tnum bg-darkBg border border-bdr rounded-full w-10 text-center py-0.5 z-10">
                    {e.phase === 2 ? '🥅' : e.minute != null ? `${e.minute}'` : '—'}
                  </span>
                </div>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}


// ── ── ── ADMIN PANEL ── ── ──
function AdminPanel({ token, m, lineups, onUpdate, onLineupsUpdate, onTimerSync }: {
  token: string; m: TMatch; lineups: TLineup[];
  onUpdate: (m: TMatch) => void; onLineupsUpdate: () => void;
  onTimerSync: () => void;
}) {
  const tt = useTT();
  const nm = useName();

  // Holds the current form values so the auto-save interval never captures stale
  // state via closure. Initialized with empty values; the sync useEffect keeps it
  // up-to-date every render.
  const draftRef = useRef({
    homeScore: m.home_score != null ? String(m.home_score) : '',
    awayScore: m.away_score != null ? String(m.away_score) : '',
    events: [] as TMatchEvent[],
    dirty: false,
  });

  // Result state — regular time
  const [homeScore, setHomeScore] = useState(m.home_score != null ? String(m.home_score) : '');
  const [awayScore, setAwayScore] = useState(m.away_score != null ? String(m.away_score) : '');
  const changeHomeScore = (v: string) => { setHomeScore(v); draftRef.current.dirty = true; };
  const changeAwayScore = (v: string) => { setAwayScore(v); draftRef.current.dirty = true; };

  // Extra time
  const [hasET, setHasET] = useState(m.home_score_et != null);
  const [homeET, setHomeET] = useState(m.home_score_et != null ? String(m.home_score_et) : '');
  const [awayET, setAwayET] = useState(m.away_score_et != null ? String(m.away_score_et) : '');

  // Penalty shootout
  const [hasPen, setHasPen] = useState(m.home_score_pen != null);
  const [homePen, setHomePen] = useState(m.home_score_pen != null ? String(m.home_score_pen) : '');
  const [awayPen, setAwayPen] = useState(m.away_score_pen != null ? String(m.away_score_pen) : '');
  const [status, setStatus] = useState(m.status);
  // Keep status in sync when the parent updates the match (e.g. after saving score).
  useEffect(() => { setStatus(m.status); }, [m.status]);
  // Keep score fields in sync when the match is updated externally (e.g. backend
  // auto-seeds 0-0 on live, or goal auto-score updates m via onUpdate). Guard on
  // dirty so a mid-edit manual value isn't overwritten before the user clicks Save.
  useEffect(() => {
    if (!draftRef.current.dirty) setHomeScore(m.home_score != null ? String(m.home_score) : '');
  }, [m.home_score]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!draftRef.current.dirty) setAwayScore(m.away_score != null ? String(m.away_score) : '');
  }, [m.away_score]);  // eslint-disable-line react-hooks/exhaustive-deps

  // Info state
  const [date, setDate] = useState(m.date ?? '');
  const [time, setTime] = useState(m.time ?? '');
  const [round, setRound] = useState(m.round ?? '');
  const [venue, setVenue] = useState(m.venue ?? '');
  const [note, setNote] = useState(m.note ?? '');
  const [stageId, setStageId] = useState(m.stage_id ? String(m.stage_id) : '');
  const [groupId, setGroupId] = useState(m.group_id ? String(m.group_id) : '');
  useEffect(() => {
    setStageId(m.stage_id ? String(m.stage_id) : '');
    setGroupId(m.group_id ? String(m.group_id) : '');
  }, [m.stage_id, m.group_id]);

  // Competition stages for stage/group editing
  const [compAges, setCompAges] = useState<TCompAge[]>([]);
  useEffect(() => {
    tCompetition(m.competition_id).then(c => setCompAges(c.ages ?? [])).catch(() => {});
  }, [m.competition_id]);
  const matchCage = compAges.find(a => a.id === m.competition_age_id);
  const matchStages = matchCage?.stages ?? [];
  const matchSelectedStage = matchStages.find(s => s.id === Number(stageId));
  const matchGroups = matchSelectedStage?.groups ?? [];

  // Events state (all in one array, sectioned in UI)
  const [events, setEvents] = useState<TMatchEvent[]>(m.events ?? []);
  // The server's result version that `events` is based on. Sent with every save so
  // the server refuses one that would erase another organizer's entries.
  const versionRef = useRef(m.result_version ?? 0);
  // Bumped when the events are reloaded after a conflict, to remount the event
  // forms — an edit in progress points at an event id that no longer exists.
  const [eventsEpoch, setEventsEpoch] = useState(0);

  // Another organizer saved first: load what the server has now.
  const reloadResult = async (): Promise<TMatch> => {
    const fresh = await tMatch(m.id, token);
    versionRef.current = fresh.result_version ?? 0;
    setEvents(fresh.events ?? []);
    const str = (v: number | null) => (v != null ? String(v) : '');
    setHasET(fresh.home_score_et != null);
    setHomeET(str(fresh.home_score_et)); setAwayET(str(fresh.away_score_et));
    setHasPen(fresh.home_score_pen != null);
    setHomePen(str(fresh.home_score_pen)); setAwayPen(str(fresh.away_score_pen));
    setEventsEpoch(n => n + 1);
    onUpdate(fresh);
    return fresh;
  };
  const isStale = (e: unknown) => e instanceof TApiError && e.code === 'stale_result';
  const staleMessage = () => tt(
    'منظّم آخر عدّل هذه المباراة. تم تحميل آخر البيانات — راجعها ثم أعد تعديلك.',
    'Another organizer changed this match. The latest data was loaded — review it, then redo your change.');

  // The manage panel is long, so split it into sub-tabs — one part at a time.
  const [subTab, setSubTab] = useState<'info' | 'potm' | 'goals' | 'cards' | 'subs' | 'lineup'>('info');

  // Players of the match — one or more.
  const [potms, setPotms] = useState<number[]>(() => (m.player_of_match ?? []).map(p => p.player_id));
  useEffect(() => { setPotms((m.player_of_match ?? []).map(p => p.player_id)); }, [m.player_of_match]);

  // ── draft auto-save ────────────────────────────────────────────────────────
  // Keep draftRef in sync with the latest render values.
  useEffect(() => { draftRef.current = { ...draftRef.current, homeScore, awayScore, events }; },
    [homeScore, awayScore, events]);

  // Recover a draft when the admin first opens the panel.
  const [recoveredDraft, setRecoveredDraft] = useState<ResultDraft | null>(null);
  useEffect(() => {
    const d = loadDraft(m.id);
    if (!d) return;
    const hasEvents = d.events.length > 0;
    const scoreDiffers =
      d.home_score !== String(m.home_score ?? '') ||
      d.away_score !== String(m.away_score ?? '');
    if (hasEvents || scoreDiffers) setRecoveredDraft(d);
  // Run once on mount — m.id / scores are stable at this point.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const restoreDraft = () => {
    if (!recoveredDraft) return;
    setHomeScore(recoveredDraft.home_score);
    setAwayScore(recoveredDraft.away_score);
    setEvents(recoveredDraft.events);
    draftRef.current.dirty = true;
    setRecoveredDraft(null);
  };
  const discardDraft = () => { clearDraft(m.id); setRecoveredDraft(null); };

  // Periodic auto-save every 10 seconds (only if something changed).
  useEffect(() => {
    const id = setInterval(() => {
      if (!draftRef.current.dirty) return;
      const { homeScore, awayScore, events } = draftRef.current;
      saveDraft(m.id, homeScore, awayScore, events);
    }, 10_000);
    return () => clearInterval(id);
  // m.id is stable for the lifetime of this component.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Removing an event saves straight away too, so there's no separate "save" step
  // to remember — every change in the event sections is persisted immediately.
  const removeEv = (id: number) => persistEvents(events.filter(e => e.id !== id));
  // Remove several events in a single save — used to drop a substitution's
  // in + out rows together without two round-trips racing on stale state.
  const removeEvs = (ids: number[]) => persistEvents(events.filter(e => !ids.includes(e.id)));

  // Roster for event forms
  const [rosters, setRosters] = useState<Record<number, TCompPlayer[]>>({});
  useEffect(() => {
    // Scope by the sub-competition (competition_age_id) when the match has one —
    // NOT by age. A team may play a sub-competition of a different age than its
    // own (e.g. a 2016 team in the 2015 bracket); its entry carries the team's
    // own age_category_id, so an age filter would drop it and its roster would
    // never load. Fall back to the age filter only for legacy matches with no
    // sub-competition assigned.
    const ageArg = m.competition_age_id ? undefined : m.age_category_id;
    tCompTeams(m.competition_id, ageArg, false, undefined, m.competition_age_id ?? undefined).then(entries => {
      [m.home_team_id, m.away_team_id].forEach(tid => {
        const entry = entries.find(x => x.team_id === tid);
        if (entry) tRoster(entry.id).then(r =>
          setRosters(prev => ({ ...prev, [tid]: (r.roster ?? []).filter(p => p.status === 'approved') }))
        );
      });
    }).catch(() => {});
  }, [m.competition_id, m.competition_age_id, m.age_category_id, m.home_team_id, m.away_team_id]);

  // Coaches for the two teams — keyed by team_id, used by the cards form.
  const [coaches, setCoaches] = useState<Record<number, TCoachPool[]>>({});
  useEffect(() => {
    tCompetitionCoaches(m.competition_id, m.competition_age_id ?? undefined).then(all => {
      const byTeam: Record<number, TCoachPool[]> = {};
      for (const c of all) {
        if (!byTeam[c.team_id]) byTeam[c.team_id] = [];
        byTeam[c.team_id].push(c);
      }
      setCoaches(byTeam);
    }).catch(() => {});
  }, [m.competition_id, m.competition_age_id]);

  // Busy / ok / err states
  const [resultBusy, setResultBusy] = useState(false);
  const [eventsBusy, setEventsBusy] = useState(false);
  const [matchOk, setMatchOk] = useState(false);
  const [potmBusy, setPotmBusy] = useState(false);
  const [potmOk, setPotmOk] = useState(false);
  const [eventsOk, setEventsOk] = useState(false);
  const [confirmDel, setConfirmDel] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [lineupWarnings, setLineupWarnings] = useState<string[]>([]);
  const router = useRouter();

  // Check that every player named in a goal/card event appears in their team's
  // submitted lineup. Returns warning strings; empty means all clear.
  const getLineupWarnings = (): string[] => {
    const CHECK = new Set(['goal', 'assist', 'yellow', 'second_yellow', 'red'] as EvType[]);
    const seen = new Set<string>();
    const out: string[] = [];
    for (const ev of events) {
      if (!ev.player_id || !ev.team_id || ev.is_own_goal) continue;
      if (!CHECK.has(ev.event_type as EvType)) continue;
      const lineup = lineups.find(l => l.team_id === ev.team_id);
      if (!lineup || lineup.slots.length === 0) continue; // no lineup → skip
      if (lineup.slots.some(s => s.player_id === ev.player_id)) continue;
      const key = `${ev.player_id}-${ev.event_type}`;
      if (!seen.has(key)) {
        seen.add(key);
        const [ar, en] = EV_LABEL_AR[ev.event_type] ?? [ev.event_type, ev.event_type];
        out.push(`${ev.player_name} — ${tt(ar, en)}`);
      }
    }
    return out;
  };

  // Serialize an events list for the /result endpoint.
  const eventsPayload = (list: TMatchEvent[] = events) => {
    // goal id for each assist — also links older assists saved without one, so
    // the next save of an old match stores the link.
    const goalOf = new Map<number, number>();
    pairAssists(list).forEach((a, gid) => goalOf.set(a.id, gid));
    return list.filter(e => e.player_id != null || e.coach_id != null).map(e => ({
    event_type: e.event_type, team_id: e.team_id,
    player_id: e.player_id, coach_id: e.coach_id ?? undefined, minute: e.minute ?? undefined,
    is_extra_time: e.is_extra_time, is_own_goal: e.is_own_goal,
    is_penalty: e.is_penalty, kick_order: e.kick_order ?? undefined,
    is_winning_kick: e.is_winning_kick,
    penalty_outcome: e.event_type === 'missed_penalty' ? (e.penalty_outcome ?? 'saved') : undefined,
    keeper_id: e.event_type === 'missed_penalty' ? (e.keeper_id ?? undefined) : undefined,
    // Ties an assist to its goal: the server gives the goal a new id and points
    // the assist's related_event_id at it (see pairAssists).
    temp_id: e.event_type === 'goal' ? e.id : undefined,
    related_temp_id: e.event_type === 'assist' ? goalOf.get(e.id) : undefined,
  }));
  };

  // Count regular-time goals for `tid`. team_id is always the benefiting team —
  // GoalSection already flips it to the opposing team for own goals — so a plain
  // equality check covers both regular goals and own goals correctly.
  const computeGoalScore = (list: TMatchEvent[], tid: number) =>
    list.filter(e =>
      e.event_type === 'goal' && !e.is_extra_time && e.team_id === tid
    ).length;

  // Persist an explicit events list (so a just-added event is saved in the same
  // click, without waiting for a state update to flush).
  const saveEvents = async (list: TMatchEvent[], base: TMatch) => {
    setEvents(list);
    // Auto-derive the score from goals only when the match is live.
    // For completed matches the organiser may have entered the final
    // result manually before logging the events, so the recorded score
    // must win over the event count in that case.
    const isLive = base.status === 'live';
    const scoreHome = isLive ? computeGoalScore(list, m.home_team_id) : (base.home_score ?? null);
    const scoreAway = isLive ? computeGoalScore(list, m.away_team_id) : (base.away_score ?? null);
    if (isLive) { setHomeScore(String(scoreHome)); setAwayScore(String(scoreAway)); }
    // ET/penalty scores are left out on purpose: the server keeps what it has.
    return tEnterResult(token, m.id, {
      home_score: scoreHome, away_score: scoreAway,
      events: eventsPayload(list),
      result_version: versionRef.current,
    });
  };
  // `added` are the events this save appends. If another organizer saved first they
  // are appended to the latest list instead; an edit or removal can't be replayed
  // that way, so the organizer is asked to redo it.
  const persistEvents = async (list: TMatchEvent[], added?: TMatchEvent[]) => {
    setErr(null); setEventsBusy(true);
    try {
      let updated: TMatch;
      try {
        updated = await saveEvents(list, m);
      } catch (e) {
        if (!isStale(e)) throw e;
        const fresh = await reloadResult();
        if (!added) throw new Error(staleMessage());
        updated = await saveEvents([...(fresh.events ?? []), ...added], fresh);
      }
      versionRef.current = updated.result_version ?? 0;
      // Clear the local draft too, so reopening the tab doesn't offer to recover
      // changes that are already saved.
      clearDraft(m.id);
      draftRef.current.dirty = false;
      onUpdate(updated); setEventsOk(true); setTimeout(() => setEventsOk(false), 1500);
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setEventsBusy(false); }
  };

  // Append the given (unsaved) events to the current list and persist in one go —
  // what the event sections' single Save button does.
  const addAndSaveEvents = (bare: Omit<TMatchEvent, 'id' | 'match_id' | 'related_event_id'>[]) => {
    const base = Date.now();
    // An assist always comes right after its goal in `bare`; link the two.
    const stamped = bare.map((ev, i) => ({
      ...ev, id: base + i, match_id: m.id,
      related_event_id: (ev.event_type === 'assist' && bare[i - 1]?.event_type === 'goal'
        ? base + i - 1 : null) as number | null,
    }));
    return persistEvents([...events, ...stamped], stamped);
  };

  // One save for the whole result-&-info section: match info (date/time/venue/
  // round/status/note/stage/group) plus the score + events.
  const saveMatch = async () => {
    // If warnings are already displayed the admin clicked "Save anyway" — skip check.
    if (lineupWarnings.length === 0) {
      const hasLineup = lineups.some(l => l.slots.length > 0);
      if (hasLineup) {
        const warnings = getLineupWarnings();
        if (warnings.length > 0) { setLineupWarnings(warnings); return; }
      }
    }
    setLineupWarnings([]);
    setErr(null); setResultBusy(true);
    try {
      // A cancelled/postponed match rejects a result server-side, so only enter
      // one otherwise.
      const hasResult = status !== 'cancelled' && status !== 'postponed';
      // Convenience auto-finish: entering a final score on a match that is still
      // scheduled marks it completed. But an explicit status change — e.g.
      // reverting a completed match back to scheduled — must win, so only
      // auto-finish when the match was scheduled and left scheduled. (The server
      // also auto-finishes a scheduled match on result entry; by deciding here
      // and setting the status last, the organizer's choice is authoritative.)
      const finalStatus =
        status === 'scheduled' && m.status === 'scheduled' &&
        homeScore !== '' && awayScore !== ''
          ? 'completed'
          : status;

      const infoPayload = {
        date: date || undefined, time: time || undefined,
        venue: venue || undefined, round: round || undefined,
        status: finalStatus, note: note || undefined,
        stage_id: stageId ? Number(stageId) : null,
        group_id: groupId ? Number(groupId) : null,
      };

      // If the match is currently blocked (cancelled/postponed) but the admin
      // is un-blocking it and entering a result, the result endpoint rejects
      // cancelled matches — so update the status first in that case.
      if (hasResult && (m.status === 'cancelled' || m.status === 'postponed') &&
          finalStatus !== 'cancelled' && finalStatus !== 'postponed') {
        await tUpdateMatch(token, m.id, infoPayload);
      }

      // 1) Score + events first. Entering a result can flip a scheduled match to
      //    completed server-side, so it must run *before* the status update —
      //    then the explicit status below is the final word.
      let savedEvents: TMatchEvent[] = m.events ?? [];
      if (hasResult) {
        const body: Record<string, unknown> = {
          home_score: homeScore === '' ? null : Number(homeScore),
          away_score: awayScore === '' ? null : Number(awayScore),
          // Always sent, so unticking ET / penalties clears them (null).
          home_score_et: hasET && homeET !== '' ? Number(homeET) : null,
          away_score_et: hasET && awayET !== '' ? Number(awayET) : null,
          home_score_pen: hasPen && homePen !== '' ? Number(homePen) : null,
          away_score_pen: hasPen && awayPen !== '' ? Number(awayPen) : null,
          events: eventsPayload(),
          result_version: versionRef.current,
        };
        const res = await tEnterResult(token, m.id, body);
        versionRef.current = res.result_version ?? 0;
        savedEvents = res.events ?? savedEvents;
      }
      // 2) Match info + status last, so the organizer's explicit status sticks.
      //    tUpdateMatch's response omits events, so carry them over from above.
      const info = await tUpdateMatch(token, m.id, infoPayload);
      clearDraft(m.id);
      draftRef.current.dirty = false;
      onUpdate({ ...info, events: savedEvents, result_version: versionRef.current });
      setMatchOk(true); setTimeout(() => setMatchOk(false), 1500);
      // Auto-start the timer when the match goes live; stop+reset when it ends.
      if (finalStatus === 'live' && m.status !== 'live') {
        tSetMatchTimer(token, m.id, 'start').catch(() => {});
        onTimerSync();
      } else if (finalStatus !== 'live' && m.status === 'live') {
        tSetMatchTimer(token, m.id, 'stop').catch(() => {});
        onTimerSync();
      }
    } catch (e) {
      if (isStale(e)) {
        try {
          draftRef.current.dirty = false;
          clearDraft(m.id);
          const fresh = await reloadResult();
          setHomeScore(fresh.home_score != null ? String(fresh.home_score) : '');
          setAwayScore(fresh.away_score != null ? String(fresh.away_score) : '');
          setErr(staleMessage());
        } catch (e2) { setErr(e2 instanceof Error ? e2.message : String(e2)); }
      } else setErr(e instanceof Error ? e.message : String(e));
    }
    finally { setResultBusy(false); }
  };

  const savePotm = async () => {
    setErr(null); setPotmBusy(true);
    try {
      const updated = await tSetPlayerOfMatch(token, m.id, potms);
      onUpdate(updated); setPotmOk(true); setTimeout(() => setPotmOk(false), 1500);
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setPotmBusy(false); }
  };


  return (
    <div className="space-y-4 p-4">
      {/* Draft recovery banner */}
      {recoveredDraft && (
        <div className="flex items-start gap-3 bg-gold/10 border border-gold/40 rounded-2xl px-4 py-3">
          <span className="text-2xl shrink-0">⚡</span>
          <div className="flex-1 min-w-0">
            <p className="text-gold font-bold text-sm">
              {tt('مسودة محفوظة', 'Draft recovered')}
              {recoveredDraft.events.length > 0 &&
                ` · ${recoveredDraft.events.length} ${tt('أحداث', 'events')}`}
            </p>
            <p className="text-hint text-[11px]">
              {tt(`محفوظة الساعة ${fmtDraftTime(recoveredDraft.saved_at)}`,
                  `Saved at ${fmtDraftTime(recoveredDraft.saved_at)}`)}
            </p>
          </div>
          <div className="flex items-center gap-3 shrink-0">
            <button onClick={restoreDraft}
              className="text-gold text-xs font-bold hover:underline">
              {tt('استعادة', 'Restore')}
            </button>
            <button onClick={discardDraft}
              className="text-hint text-xs hover:text-text">
              {tt('تجاهل', 'Discard')}
            </button>
          </div>
        </div>
      )}

      <ErrorNote>{err}</ErrorNote>

      {/* Sub-tabs: the manage panel is long, so show one part at a time. */}
      {(() => {
        const goalCount = events.filter(e => e.event_type === 'goal').length;
        const cardCount = events.filter(e => (['yellow', 'second_yellow', 'red'] as EvType[]).includes(e.event_type)).length;
        const subCount = events.filter(e => e.event_type === 'substitution_in').length;
        const tabs: { k: typeof subTab; label: string; count?: number }[] = [
          { k: 'info',   label: tt('📋 البيانات', '📋 Info') },
          { k: 'potm',   label: tt('🎖️ الأفضل', '🎖️ POTM') },
          { k: 'goals',  label: tt('⚽ الأهداف', '⚽ Goals'), count: goalCount },
          { k: 'cards',  label: tt('🟨 البطاقات', '🟨 Cards'), count: cardCount },
          { k: 'subs',   label: tt('🔁 التبديلات', '🔁 Subs'), count: subCount },
          { k: 'lineup', label: tt('👥 التشكيلة', '👥 Lineup') },
        ];
        return (
          <div className="flex gap-1 overflow-x-auto -mx-1 px-1 pb-1">
            {tabs.map(t => (
              <button key={t.k} onClick={() => setSubTab(t.k)}
                className={`shrink-0 px-3 py-1.5 rounded-full text-xs font-bold border transition-colors ${
                  subTab === t.k ? 'bg-aqua text-on-accent border-aqua' : 'text-hint border-bdr hover:border-aqua/50'
                }`}>
                {t.label}{t.count ? ` (${t.count})` : ''}
              </button>
            ))}
          </div>
        );
      })()}

      {/* 1. Match result & info — one save for the score, events and all match details */}
      {subTab === 'info' && (
      <Section title={tt('نتيجة وبيانات المباراة', 'Match result & info')}>
        {/* Regular time */}
        <p className="text-hint text-[11px] font-bold">{tt('الوقت الأصلي (90 دقيقة)', 'Regular time (90 min)')}</p>
        <div className="flex items-center justify-center gap-6 py-1">
          <ScoreInput label={nm(m.home_team_name, m.home_team_name_en)} value={homeScore} onChange={changeHomeScore} />
          <span className="text-hint font-black text-2xl">-</span>
          <ScoreInput label={nm(m.away_team_name, m.away_team_name_en)} value={awayScore} onChange={changeAwayScore} />
        </div>

        {/* Extra time toggle */}
        <label className="flex items-center gap-2 text-teal text-xs font-bold cursor-pointer mt-1">
          <input type="checkbox" checked={hasET} onChange={e => {
            setHasET(e.target.checked);
            if (!e.target.checked) { setHomeET(''); setAwayET(''); setHasPen(false); setHomePen(''); setAwayPen(''); }
          }} />
          {tt('اللعب امتد لوقت إضافي', 'Match went to extra time')}
        </label>

        {hasET && (<>
          <p className="text-hint text-[11px] font-bold mt-2">
            {tt('بعد الوقت الإضافي (النتيجة التراكمية)', 'After extra time (cumulative score)')}
          </p>
          <div className="flex items-center justify-center gap-6 py-1">
            <ScoreInput label={nm(m.home_team_name, m.home_team_name_en)} value={homeET} onChange={setHomeET} />
            <span className="text-hint font-black text-2xl">-</span>
            <ScoreInput label={nm(m.away_team_name, m.away_team_name_en)} value={awayET} onChange={setAwayET} />
          </div>

          {/* Penalty shootout toggle — only if ET ended in a draw */}
          <label className="flex items-center gap-2 text-teal text-xs font-bold cursor-pointer mt-1">
            <input type="checkbox" checked={hasPen} onChange={e => {
              setHasPen(e.target.checked);
              if (!e.target.checked) { setHomePen(''); setAwayPen(''); }
            }} />
            {tt('الوقت الإضافي انتهى بالتعادل — ضربات جزاء', 'Extra time drew — penalty shootout')}
          </label>

          {hasPen && (<>
            <p className="text-hint text-[11px] font-bold mt-2">
              {tt('نتيجة ضربات الجزاء', 'Penalty shootout score')}
            </p>
            <div className="flex items-center justify-center gap-6 py-1">
              <ScoreInput label={nm(m.home_team_name, m.home_team_name_en)} value={homePen} onChange={setHomePen} />
              <span className="text-hint font-black text-2xl">-</span>
              <ScoreInput label={nm(m.away_team_name, m.away_team_name_en)} value={awayPen} onChange={setAwayPen} />
            </div>
          </>)}
        </>)}

        {lineupWarnings.length > 0 && (
          <div className="bg-gold/10 border border-gold/40 rounded-xl p-3 space-y-2">
            <p className="text-gold font-bold text-xs">
              ⚠️ {tt('لاعبون في الأحداث غير موجودين في التشكيلة:', 'Event players missing from lineup:')}
            </p>
            <ul className="space-y-0.5">
              {lineupWarnings.map((w, i) => (
                <li key={i} className="text-[11px] text-hint">• {w}</li>
              ))}
            </ul>
            <div className="flex items-center gap-3 pt-1">
              <button onClick={saveMatch}
                className="text-xs font-bold text-gold border border-gold/40 rounded-lg px-3 py-1.5 hover:bg-gold/10">
                {tt('حفظ على أي حال', 'Save anyway')}
              </button>
              <button onClick={() => setLineupWarnings([])}
                className="text-xs text-hint hover:text-text">
                {tt('مراجعة', 'Review')}
              </button>
            </div>
          </div>
        )}

        {/* Match details */}
        <div className="grid grid-cols-2 gap-2 border-t border-bdr/50 pt-3">
          <Field label={tt('التاريخ', 'Date')}><input type="date" value={date} onChange={e => setDate(e.target.value)} className={inputCls} /></Field>
          <Field label={tt('الوقت', 'Time')}><input type="time" value={time} onChange={e => setTime(e.target.value)} className={inputCls} /></Field>
          <Field label={tt('الجولة', 'Round')}><input value={round} onChange={e => setRound(e.target.value)} className={inputCls} /></Field>
          <Field label={tt('الملعب', 'Venue')}><input value={venue} onChange={e => setVenue(e.target.value)} className={inputCls} /></Field>
          {matchStages.length > 0 && (
            <Field label={tt('الدور', 'Stage')}>
              <select value={stageId} onChange={e => { setStageId(e.target.value); setGroupId(''); }} className={inputCls}>
                <option value="">— {tt('بدون دور', 'No stage')}</option>
                {matchStages.map(s => (
                  <option key={s.id} value={s.id}>
                    {s.name || tt(({ league: 'دوري', group: 'مجموعات', knockout: 'خروج المغلوب' } as Record<string,string>)[s.type] ?? s.type, s.type)}
                  </option>
                ))}
              </select>
            </Field>
          )}
          {matchSelectedStage?.type === 'group' && matchGroups.length > 0 && (
            <Field label={tt('المجموعة', 'Group')}>
              <select value={groupId} onChange={e => setGroupId(e.target.value)} className={inputCls}>
                <option value="">— {tt('بدون مجموعة', 'No group')}</option>
                {matchGroups.map(g => (
                  <option key={g.id} value={g.id}>{g.name || `Group ${g.id}`}</option>
                ))}
              </select>
            </Field>
          )}
        </div>
        <Field label={tt('الحالة', 'Status')}>
          <select value={status} onChange={e => {
            const s = e.target.value as TMatch['status'];
            setStatus(s);
            // Seed score to 0-0 on the first transition to live so the organiser
            // never sees an empty scoreboard when a match kicks off.
            if (s === 'live' && homeScore === '' && awayScore === '') {
              setHomeScore('0'); setAwayScore('0');
            }
          }} className={inputCls}>
            <option value="scheduled">{tt('مجدولة', 'Scheduled')}</option>
            <option value="live">{tt('مباشرة', 'Live')}</option>
            <option value="completed">{tt('انتهت', 'Completed')}</option>
            <option value="postponed">{tt('مؤجلة', 'Postponed')}</option>
            <option value="cancelled">{tt('ملغاة', 'Cancelled')}</option>
          </select>
        </Field>

        {/* Note */}
        <Field label={tt('ملاحظة المباراة (تظهر للجميع)', 'Match note (visible to all)')}>
          <textarea value={note} onChange={e => setNote(e.target.value)} rows={2}
            maxLength={512} className={inputCls + ' resize-none'}
            placeholder={tt('مثال: فاز الفريق بسبب غياب المنافس', 'e.g. Team won due to opponent absence')} />
        </Field>
        <div className="text-end"><span className="text-hint text-[10px] tabular-nums">{note.length}/512</span></div>

        <div className="flex items-center gap-2">
          <PrimaryButton onClick={saveMatch} disabled={resultBusy} className="w-full">
            {resultBusy ? tt('…', '…') : tt('حفظ', 'Save')}
          </PrimaryButton>
          {matchOk && <span className="text-win text-lg font-bold">✓</span>}
        </div>
      </Section>
      )}

      {/* 2. Player of the match — its own save. The pickable players are the ones
          who actually played (the submitted lineup); falls back to the full
          approved roster if no lineup was posted, like the goal/card pickers. */}
      {subTab === 'potm' && (
      <Section title={tt('🎖️ رجل المباراة', '🎖️ Player of the match')}>
        <p className="text-hint text-[11px]">{tt('اختر لاعبًا واحدًا أو أكثر', 'Pick one or more players')}</p>
        {(() => {
          type PotmRow = { player_id: number; player_name: string | null; player_name_en: string | null; photo_path: string | null; team_name: string };
          const allRows: PotmRow[] = [m.home_team_id, m.away_team_id].flatMap(tid => {
            const teamName = nm(tid === m.home_team_id ? m.home_team_name : m.away_team_name, tid === m.home_team_id ? m.home_team_name_en : m.away_team_name_en);
            const slots = lineups.find(l => l.team_id === tid)?.slots.filter(s => s.player_id != null) ?? [];
            if (slots.length > 0)
              return slots.map(s => ({ player_id: s.player_id!, player_name: s.player_name, player_name_en: s.player_name_en ?? null, photo_path: s.photo_path, team_name: teamName }));
            return (rosters[tid] ?? []).map(p => ({ player_id: p.player_id, player_name: p.player_name, player_name_en: p.player_name_en ?? null, photo_path: p.photo_path, team_name: teamName }));
          });
          if (allRows.length === 0) return <p className="text-hint text-xs">{tt('لا لاعبين', 'No players')}</p>;
          return (
            <div className="rounded-xl border border-bdr/50 overflow-hidden">
              {allRows.map(p => {
                const checked = potms.includes(p.player_id);
                return (
                  <label key={p.player_id}
                    className={`flex items-center gap-3 px-3 py-2 cursor-pointer transition-colors ${checked ? 'bg-gold/10' : 'hover:bg-cardBg2/60'}`}>
                    <LogoAvatar src={p.photo_path} name={p.player_name} size={30} />
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-bold text-text truncate">{nm(p.player_name, p.player_name_en)}</p>
                      <p className="text-[11px] text-hint truncate">{p.team_name}</p>
                    </div>
                    <input type="checkbox" checked={checked}
                      onChange={() => setPotms(prev => checked ? prev.filter(id => id !== p.player_id) : [...prev, p.player_id])}
                      className="w-4 h-4 shrink-0 accent-[#c89b3c]" />
                  </label>
                );
              })}
            </div>
          );
        })()}
        {potms.length > 0 && (
          <button onClick={() => setPotms([])} className="text-hint text-xs hover:text-text">
            {tt('مسح الكل', 'Clear all')}
          </button>
        )}
        <div className="flex items-center gap-2">
          <PrimaryButton onClick={savePotm} disabled={potmBusy} className="text-sm">
            {potmBusy ? tt('…', '…') : tt('حفظ', 'Save')}
          </PrimaryButton>
          {potmOk && <span className="text-win text-sm font-bold">✓</span>}
        </div>
      </Section>
      )}

      {/* 4. Goals */}
      {subTab === 'goals' && (
      <GoalSection
        key={eventsEpoch}
        events={events}
        m={m}
        rosters={rosters}
        lineups={lineups}
        onRemove={removeEv}
        onReplace={persistEvents}
        onSave={addAndSaveEvents}
        saving={eventsBusy}
        ok={eventsOk}
        tt={tt}
      />
      )}

      {/* 5. Cards */}
      {subTab === 'cards' && (
      <EventSection
        key={eventsEpoch}
        title={tt('البطاقات', 'Cards')}
        icon="🟨"
        events={events}
        types={['yellow', 'second_yellow', 'red']}
        m={m}
        rosters={rosters}
        coaches={coaches}
        lineups={lineups}
        onRemove={removeEv}
        onReplace={persistEvents}
        onSave={addAndSaveEvents}
        saving={eventsBusy}
        ok={eventsOk}
        tt={tt}
      />
      )}

      {/* Penalties in play that did not go in (a scored one is a goal ticked
          «ركلة جزاء»). Kept apart from the shootout takers below. */}
      {subTab === 'goals' && (
        <EventSection
          key={`miss-${eventsEpoch}`}
          title={tt('ضربات جزاء ضائعة', 'Missed penalties')}
          icon="❌"
          events={events}
          types={['missed_penalty']}
          m={m}
          rosters={rosters}
          lineups={lineups}
          onRemove={removeEv}
          onReplace={persistEvents}
          onSave={addAndSaveEvents}
          saving={eventsBusy}
          ok={eventsOk}
          tt={tt}
        />
      )}

      {/* 6. Penalty shootout takers — only shown when a shootout was recorded (Goals tab) */}
      {subTab === 'goals' && hasPen && (
        <EventSection
          key={`pen-${eventsEpoch}`}
          title={tt('ضاربو الجزاء', 'Penalty takers')}
          icon="🎯"
          events={events}
          types={['penalty_scored', 'penalty_missed']}
          m={m}
          rosters={rosters}
          lineups={lineups}
          onRemove={removeEv}
          onReplace={persistEvents}
          onSave={addAndSaveEvents}
          saving={eventsBusy}
          ok={eventsOk}
          tt={tt}
        />
      )}

      {/* 7. Substitutions */}
      {subTab === 'subs' && (
      <SubSection
        key={eventsEpoch}
        events={events}
        m={m}
        lineups={lineups}
        onRemove={removeEvs}
        onReplace={persistEvents}
        onSave={addAndSaveEvents}
        saving={eventsBusy}
        ok={eventsOk}
        tt={tt}
      />
      )}

      {/* 7. Lineup links */}
      {subTab === 'lineup' && (
      <Section title={tt('التشكيلة', 'Lineup')}>
        <div className="space-y-2">
          {[m.home_team_id, m.away_team_id].map(tid => {
            const l = lineups.find(x => x.team_id === tid);
            return (
              <Link key={tid} href={`/lineup?match=${m.id}&team=${tid}`}
                className="flex items-center justify-between bg-darkBg border border-bdr rounded-xl px-3 py-2.5 hover:border-aqua/40 transition-colors">
                <span className="text-text text-sm font-bold">{teamLabel(m, tid, nm)}</span>
                <span className="text-aqua text-xs font-bold">
                  {l ? `${tt('تعديل', 'Edit')} (${l.slots.filter(s => !s.is_substitute).length} ${tt('لاعب', 'players')})` : tt('إضافة ←', 'Add →')}
                </span>
              </Link>
            );
          })}
        </div>
      </Section>
      )}

      {/* 8. Delete (Info tab) */}
      {subTab === 'info' && (
      <Section title={tt('حذف المباراة', 'Delete match')} danger>
        <p className="text-hint text-[11px]">
          {tt('يحذف المباراة وجميع أحداثها وتشكيلاتها نهائيًا.', 'Permanently deletes the match and all its events and lineups.')}
        </p>
        {!confirmDel ? (
          <button onClick={() => setConfirmDel(true)}
            className="text-loss text-sm font-bold border border-loss/40 rounded-lg px-4 py-2 hover:bg-loss/10">
            {tt('حذف', 'Delete')}
          </button>
        ) : (
          <div className="flex items-center gap-2">
            <button onClick={() => setConfirmDel(false)} className="text-hint text-xs font-bold px-3 py-2">{tt('إلغاء', 'Cancel')}</button>
            <button onClick={async () => { await tDeleteMatch(token, m.id); router.back(); router.refresh(); }}
              className="bg-loss text-white font-bold px-4 py-2 rounded-lg text-sm">
              {tt('تأكيد الحذف', 'Confirm delete')}
            </button>
          </div>
        )}
      </Section>
      )}
    </div>
  );
}

function Section({ title, children, danger }: { title: string; children: React.ReactNode; danger?: boolean }) {
  return (
    <Card className={`p-4 space-y-3 ${danger ? 'border-loss/25' : ''}`}>
      <p className="font-black text-text text-sm border-b border-bdr/50 pb-2">{title}</p>
      {children}
    </Card>
  );
}

function ScoreInput({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  return (
    <div className="flex flex-col items-center gap-1">
      <input type="number" value={value} onChange={e => onChange(e.target.value)} min={0}
        className="w-16 bg-darkBg border border-bdr rounded-xl px-2 py-2 text-center text-aqua font-extrabold text-2xl tnum outline-none focus:border-aqua" />
      <span className="text-[11px] text-hint text-center max-w-[80px] truncate">{label}</span>
    </div>
  );
}

// An event's «في الوقت الإضافي» box only makes sense when the match can go to
// extra time: a knockout stage, or a match whose ET score is already entered.
// In a league/group match a ticked box silently drops the goal from the score
// (match 380 showed 9 goals but 4-4), so the box is hidden there - unless the
// event being edited already carries the flag, so it can still be unticked.
const matchCanHaveET = (m: TMatch) =>
  m.stage_type === 'knockout' || m.home_score_et != null || m.away_score_et != null;

function GoalSection({ events, m, rosters, lineups, onRemove, onReplace, onSave, saving, ok, tt }: {
  events: TMatchEvent[]; m: TMatch; rosters: Record<number, TCompPlayer[]>; lineups: TLineup[];
  onRemove: (id: number) => void;
  onReplace: (list: TMatchEvent[]) => void;
  onSave: (bare: Omit<TMatchEvent, 'id' | 'match_id' | 'related_event_id'>[]) => void;
  saving: boolean; ok: boolean;
  tt: (ar: string, en: string) => string;
}) {
  const nm = useName();
  const homeName = nm(m.home_team_name, m.home_team_name_en);
  const awayName = nm(m.away_team_name, m.away_team_name_en);
  const goalEvs  = events.filter(e => e.event_type === 'goal');
  const assistOf = pairAssists(events);

  // The lineup (or, if none, the approved roster) for a given team — used by both
  // the add form and the inline edit picker.
  // When the match is live and a lineup exists, narrow to players currently on
  // the pitch (starters + subbed-in, minus subbed-out) so the organizer doesn't
  // accidentally attribute a goal to a player sitting on the bench. For finished
  // matches show the full lineup so a corrected result can credit a subbed-off player.
  const rosterFor = (tid: number) => {
    const slots = lineups.find(l => l.team_id === tid)?.slots.filter(s => s.player_id != null) ?? [];
    const full = slots.length > 0
      ? slots.map(s => ({ player_id: s.player_id!, player_name: s.player_name }))
      : (rosters[tid] ?? []).map(p => ({ player_id: p.player_id, player_name: p.player_name }));
    if (m.status === 'live' && slots.length > 0) {
      const subbedIn  = new Set(events.filter(e => e.event_type === 'substitution_in'  && e.team_id === tid && e.player_id != null).map(e => e.player_id!));
      const subbedOut = new Set(events.filter(e => e.event_type === 'substitution_out' && e.team_id === tid && e.player_id != null).map(e => e.player_id!));
      const starters  = new Set(slots.filter(s => !s.is_substitute).map(s => s.player_id!));
      const onField   = new Set([...starters, ...subbedIn].filter(id => !subbedOut.has(id)));
      return full.filter(p => onField.has(p.player_id));
    }
    return full;
  };

  const [evTeam,   setEvTeam]   = useState(String(m.home_team_id));
  const [evScorer, setEvScorer] = useState('');
  const [evAssist, setEvAssist] = useState('');
  const [evMinute, setEvMinute] = useState('');
  const [isOwnGoal, setIsOwnGoal] = useState(false);
  const [isPenalty, setIsPenalty] = useState(false);
  const [isGoalET,  setIsGoalET]  = useState(false);

  // Edit an existing goal by loading it into the form below (youthscores-style),
  // with the full field set — team, scorer, assist, minute, own-goal, penalty.
  // Save then replaces the goal (and its old assist) instead of appending.
  const [editId, setEditId] = useState<number | null>(null);
  const [editAssistId, setEditAssistId] = useState<number | null>(null);
  const resetForm = () => {
    setEvScorer(''); setEvAssist(''); setEvMinute('');
    setIsOwnGoal(false); setIsPenalty(false); setIsGoalET(false);
  };
  const cancelEdit = () => { setEditId(null); setEditAssistId(null); resetForm(); };
  const startEdit = (g: TMatchEvent, assist?: TMatchEvent) => {
    const scorerTeam = g.is_own_goal
      ? (g.team_id === m.home_team_id ? m.away_team_id : m.home_team_id)
      : g.team_id!;
    setEvTeam(String(scorerTeam));
    setEvScorer(g.player_id != null ? String(g.player_id) : '');
    setEvAssist(assist?.player_id != null ? String(assist.player_id) : '');
    setEvMinute(g.minute != null ? String(g.minute) : '');
    setIsOwnGoal(g.is_own_goal); setIsPenalty(g.is_penalty); setIsGoalET(g.is_extra_time);
    setEditId(g.id); setEditAssistId(assist?.id ?? null);
  };

  const teamId = Number(evTeam);
  const roster = rosterFor(teamId);

  // Build the goal (+ optional assist) — append a new one, or replace the goal
  // being edited (and its old assist) in place.
  const save = () => {
    if (!evScorer) return;
    const scorer   = roster.find(p => String(p.player_id) === evScorer);
    const assister = evAssist && !isOwnGoal && evAssist !== evScorer ? roster.find(p => String(p.player_id) === evAssist) : null;
    const minute   = evMinute ? Number(evMinute) : null;
    // Own goal: credit the opposing team.
    const creditTeam = isOwnGoal
      ? (Number(evTeam) === m.home_team_id ? m.away_team_id : m.home_team_id)
      : Number(evTeam);
    if (editId != null) {
      const base = events.filter(e => e.id !== editId && e.id !== editAssistId);
      const goal: TMatchEvent = {
        id: editId, match_id: m.id, related_event_id: null,
        event_type: 'goal', team_id: creditTeam,
        player_id: scorer?.player_id ?? null, player_name: scorer?.player_name ?? evScorer,
        player_name_en: null, coach_id: null, coach_name: null, coach_name_en: null, minute,
        is_extra_time: isGoalET, is_own_goal: isOwnGoal, is_penalty: isPenalty,
        kick_order: null, is_winning_kick: false,
      };
      const list = [...base, goal];
      if (assister) list.push({
        id: editAssistId ?? Date.now(), match_id: m.id, related_event_id: editId,
        event_type: 'assist', team_id: Number(evTeam),
        player_id: assister.player_id, player_name: assister.player_name ?? '',
        player_name_en: null, coach_id: null, coach_name: null, coach_name_en: null, minute,
        is_extra_time: isGoalET, is_own_goal: false, is_penalty: false,
        kick_order: null, is_winning_kick: false,
      });
      onReplace(list);
      cancelEdit();
      return;
    }
    const bare: Omit<TMatchEvent, 'id' | 'match_id' | 'related_event_id'>[] = [{
      event_type: 'goal', team_id: creditTeam,
      player_id: scorer?.player_id ?? null, player_name: scorer?.player_name ?? evScorer,
      player_name_en: null, coach_id: null, coach_name: null, coach_name_en: null, minute,
      is_extra_time: isGoalET, is_own_goal: isOwnGoal, is_penalty: isPenalty,
      kick_order: null, is_winning_kick: false,
    }];
    if (assister) {
      bare.push({ event_type: 'assist', team_id: Number(evTeam),
        player_id: assister.player_id, player_name: assister.player_name ?? '',
        player_name_en: null, coach_id: null, coach_name: null, coach_name_en: null, minute,
        is_extra_time: isGoalET, is_own_goal: false, is_penalty: false,
        kick_order: null, is_winning_kick: false });
    }
    onSave(bare);
    resetForm();
  };

  return (
    <Card className="p-4 space-y-3">
      <p className="font-black text-text text-sm border-b border-bdr/50 pb-2">⚽ {tt('الأهداف', 'Goals')}</p>

      {goalEvs.length > 0 && (
        <div className="space-y-1">
          {goalEvs.map(g => {
            const assist = assistOf.get(g.id);
            return (
              <div key={g.id} className={`border rounded-lg px-3 py-1.5 ${editId === g.id ? 'bg-aqua/10 border-aqua/50' : 'bg-darkBg/60 border-bdr'}`}>
                <div className="flex items-center gap-2">
                  <span className="text-base">⚽</span>
                  <span className="text-text text-xs flex-1 font-bold">{g.player_name}</span>
                  <div className="flex items-center gap-1">
                    {g.is_own_goal && <span className="text-[9px] font-bold text-loss bg-loss/10 rounded px-1">OG</span>}
                    {g.is_penalty && <span className="text-[9px] font-bold text-gold bg-gold/10 rounded px-1">{tt('جزاء', 'Pen')}</span>}
                    {g.is_extra_time && <span className="text-[9px] font-bold text-teal bg-teal/10 rounded px-1">{tt('و.إ', 'ET')}</span>}
                  </div>
                  <span className="text-[11px] text-hint tabular-nums">
                    {(g.team_id === m.home_team_id ? homeName : awayName).slice(0, 10)}
                    {g.minute != null && ` · ${g.minute}'`}
                  </span>
                  <button onClick={() => startEdit(g, assist)} className="text-aqua hover:underline text-[11px] font-bold shrink-0">{tt('تعديل', 'Edit')}</button>
                  <button onClick={() => { onRemove(g.id); if (assist) onRemove(assist.id); }}
                    className="text-hint hover:text-loss text-xs shrink-0">✕</button>
                </div>
                {assist && (
                  <p className="text-[11px] text-teal ps-7 mt-0.5">🅰️ {tt('صناعة', 'Assist')}: {assist.player_name}</p>
                )}
              </div>
            );
          })}
        </div>
      )}

      <div className="border-t border-bdr/50 pt-3 space-y-2">
        {editId != null && (
          <div className="flex items-center justify-between">
            <span className="text-aqua text-[11px] font-bold">✎ {tt('تعديل هدف', 'Editing goal')}</span>
            <button onClick={cancelEdit} className="text-hint hover:text-text text-[11px] font-bold">{tt('إلغاء التعديل', 'Cancel edit')}</button>
          </div>
        )}
        <div className="grid grid-cols-2 gap-2">
          <Field label={tt('الفريق', 'Team')}>
            <select value={evTeam} onChange={e => { setEvTeam(e.target.value); setEvScorer(''); setEvAssist(''); }} className={inputCls}>
              <option value={m.home_team_id}>{homeName}</option>
              <option value={m.away_team_id}>{awayName}</option>
            </select>
          </Field>
          <Field label={tt('الدقيقة', 'Minute')}>
            <input type="number" value={evMinute} onChange={e => setEvMinute(e.target.value)}
              min={1} max={120} placeholder="45" className={inputCls} />
          </Field>
          <Field label={tt('صاحب الهدف', 'Goal scorer')}>
            <select value={evScorer} onChange={e => setEvScorer(e.target.value)} className={inputCls}>
              <option value="">—</option>
              {roster.map(p => <option key={p.player_id} value={String(p.player_id)}>{p.player_name}</option>)}
            </select>
          </Field>
          <Field label={tt('صانع الهدف', 'Assist')}>
            <select value={evAssist} onChange={e => setEvAssist(e.target.value)} className={inputCls}>
              <option value="">{tt('لا صناعة', 'None')}</option>
              {roster.filter(p => String(p.player_id) !== evScorer).map(p =>
                <option key={p.player_id} value={String(p.player_id)}>{p.player_name}</option>)}
            </select>
          </Field>
        </div>
        <div className="flex flex-wrap gap-4">
          <label className="flex items-center gap-1.5 text-[11px] text-teal font-bold cursor-pointer">
            <input type="checkbox" checked={isOwnGoal} onChange={e => setIsOwnGoal(e.target.checked)} />
            {tt('هدف في مرماه', 'Own goal')}
          </label>
          <label className="flex items-center gap-1.5 text-[11px] text-teal font-bold cursor-pointer">
            <input type="checkbox" checked={isPenalty} onChange={e => setIsPenalty(e.target.checked)} />
            {tt('ركلة جزاء (خلال المباراة)', 'Penalty (in play)')}
          </label>
          {(matchCanHaveET(m) || isGoalET) && (
          <label className="flex items-center gap-1.5 text-[11px] text-teal font-bold cursor-pointer">
            <input type="checkbox" checked={isGoalET} onChange={e => setIsGoalET(e.target.checked)} />
            {tt('في الوقت الإضافي', 'Extra time')}
          </label>
          )}
        </div>
        <button onClick={save} disabled={saving || !evScorer}
          className="w-full bg-aqua text-on-accent text-xs font-bold rounded-lg py-2.5 disabled:opacity-50">
          {ok ? '✓' : saving ? tt('…', '…') : editId != null ? tt('حفظ التعديل', 'Save edit') : tt('حفظ الهدف', 'Save goal')}
        </button>
      </div>
    </Card>
  );
}

function EventSection({ title, icon, events, types, m, rosters, lineups, coaches, onRemove, onReplace, onSave, saving, ok, tt }: {
  title: string; icon: string;
  events: TMatchEvent[]; types: EvType[];
  m: TMatch; rosters: Record<number, TCompPlayer[]>; lineups: TLineup[];
  coaches?: Record<number, TCoachPool[]>;
  onRemove: (id: number) => void;
  onReplace: (list: TMatchEvent[]) => void;
  onSave: (bare: Omit<TMatchEvent, 'id' | 'match_id' | 'related_event_id'>[]) => void;
  saving: boolean; ok: boolean;
  tt: (ar: string, en: string) => string;
}) {
  const nm = useName();
  const homeName = nm(m.home_team_name, m.home_team_name_en);
  const awayName = nm(m.away_team_name, m.away_team_name_en);
  const shown = events.filter(e => types.includes(e.event_type));
  const [evType, setEvType] = useState<string>(types[0]);
  const [evTeam, setEvTeam] = useState(String(m.home_team_id));
  const [evPlayer, setEvPlayer] = useState('');
  const [evCoach, setEvCoach] = useState('');
  const [evMinute, setEvMinute] = useState('');
  const [isEvET, setIsEvET] = useState(false);
  // Penalty-shootout fields (only used when types includes penalty_scored/missed).
  const isPenSection = types.includes('penalty_scored' as EvType);
  const [kickOrder, setKickOrder] = useState('');
  const [isWinningKick, setIsWinningKick] = useState(false);
  // Missed penalties in play: how it was missed, and the opposing keeper who
  // saved it (optional).
  const isMissSection = types.includes('missed_penalty' as EvType);
  const [outcome, setOutcome] = useState<'saved' | 'off_target'>('saved');
  const [evKeeper, setEvKeeper] = useState('');
  // Cards section: subject toggle — player or coach.
  const CARD_EV = new Set(['yellow', 'second_yellow', 'red'] as EvType[]);
  const isCardSection = types.some(t => CARD_EV.has(t as EvType));
  const [subject, setSubject] = useState<'player' | 'coach'>('player');

  // Edit an existing event by loading it into the form below (youthscores-style),
  // with the full field set — type, team, player, minute, flags. Save then
  // replaces it in place instead of appending.
  const [editId, setEditId] = useState<number | null>(null);

  // The lineup (or approved roster) for a team — used by the add form and edit.
  // Cards during a live match (same rule as the goal/assist picker): narrow to
  // players currently on the pitch — starters + subbed-in, minus subbed-out and
  // minus anyone already sent off. The player of the event being edited stays
  // selectable so an existing card can still be corrected.
  const rosterFor = (tid: number) => {
    const slots = lineups.find(l => l.team_id === tid)?.slots.filter(s => s.player_id != null) ?? [];
    const full = slots.length > 0
      ? slots.map(s => ({ player_id: s.player_id!, player_name: s.player_name }))
      : (rosters[tid] ?? []).map(p => ({ player_id: p.player_id, player_name: p.player_name }));
    if (isCardSection && m.status === 'live' && slots.length > 0) {
      const teamEv    = events.filter(e => e.team_id === tid && e.player_id != null && e.id !== editId);
      const subbedIn  = new Set(teamEv.filter(e => e.event_type === 'substitution_in').map(e => e.player_id!));
      const subbedOut = new Set(teamEv.filter(e => e.event_type === 'substitution_out').map(e => e.player_id!));
      const sentOff   = new Set(sentOffMinutes(events.filter(e => e.id !== editId), tid).keys());
      const starters  = new Set(slots.filter(s => !s.is_substitute).map(s => s.player_id!));
      const onField   = new Set([...starters, ...subbedIn].filter(id => !subbedOut.has(id) && !sentOff.has(id)));
      const editing   = editId != null ? events.find(e => e.id === editId)?.player_id : null;
      return full.filter(p => onField.has(p.player_id) || p.player_id === editing);
    }
    return full;
  };
  const resetForm = () => {
    setEvPlayer(''); setEvCoach(''); setEvMinute(''); setIsEvET(false);
    if (isPenSection) { setKickOrder(''); setIsWinningKick(false); }
    if (isMissSection) { setOutcome('saved'); setEvKeeper(''); }
  };
  const cancelEdit = () => { setEditId(null); resetForm(); };
  const startEdit = (e: TMatchEvent) => {
    setEvType(e.event_type);
    setEvTeam(e.team_id != null ? String(e.team_id) : String(m.home_team_id));
    if (isCardSection && e.coach_id != null) {
      setSubject('coach');
      setEvCoach(String(e.coach_id));
      setEvPlayer('');
    } else {
      setSubject('player');
      setEvPlayer(e.player_id != null ? String(e.player_id) : '');
      setEvCoach('');
    }
    setEvMinute(e.minute != null ? String(e.minute) : '');
    setIsEvET(e.is_extra_time);
    if (isPenSection) {
      setKickOrder(e.kick_order != null ? String(e.kick_order) : '');
      setIsWinningKick(e.is_winning_kick);
    }
    if (isMissSection) {
      setOutcome(e.penalty_outcome === 'off_target' ? 'off_target' : 'saved');
      setEvKeeper(e.keeper_id != null ? String(e.keeper_id) : '');
    }
    setEditId(e.id);
  };

  const teamId = Number(evTeam);
  const roster = rosterFor(teamId);
  const otherTeamId = teamId === m.home_team_id ? m.away_team_id : m.home_team_id;
  const keepers = isMissSection && otherTeamId != null ? rosterFor(otherTeamId) : [];
  // The pool lists current staff only. A carded coach who has since left stays
  // selectable while their own card is being edited, so saving doesn't lose them.
  const editingEv = editId != null ? events.find(e => e.id === editId) : undefined;
  const formerCoach = editingEv?.coach_id != null && editingEv.team_id === teamId
    && !((coaches ?? {})[teamId] ?? []).some(c => c.id === editingEv.coach_id)
    ? { id: editingEv.coach_id, name: editingEv.coach_name ?? '—', name_en: editingEv.coach_name_en }
    : null;

  // Build the event — append a new one, or replace the one being edited.
  const save = () => {
    const isCoach = isCardSection && subject === 'coach';
    if (isCoach ? !evCoach : !evPlayer) return;
    const teamCoaches = (coaches ?? {})[teamId] ?? [];
    const coach = isCoach ? (teamCoaches.find(c => String(c.id) === evCoach) ?? formerCoach) : null;
    const player = !isCoach ? roster.find(p => String(p.player_id) === evPlayer) : null;
    const fields = {
      event_type: evType as EvType,
      team_id: Number(evTeam),
      player_id: player?.player_id ?? null,
      player_name: player?.player_name ?? (!isCoach ? evPlayer : null),
      player_name_en: null as string | null,
      coach_id: coach?.id ?? null,
      coach_name: coach?.name ?? (isCoach ? evCoach : null),
      coach_name_en: coach?.name_en ?? null,
      minute: evMinute ? Number(evMinute) : null,
      is_extra_time: isEvET,
      is_own_goal: false,
      is_penalty: false,
      kick_order: isPenSection && kickOrder ? Number(kickOrder) : null,
      is_winning_kick: isPenSection ? isWinningKick : false,
      ...(isMissSection ? (() => {
        const keeper = outcome === 'saved' ? keepers.find(p => String(p.player_id) === evKeeper) : undefined;
        return {
          penalty_outcome: outcome,
          keeper_id: keeper?.player_id ?? null,
          keeper_name: keeper?.player_name ?? null,
          keeper_name_en: null,
        };
      })() : {}),
    };
    if (editId != null) {
      onReplace(events.map(e => e.id === editId ? { ...e, ...fields } : e));
      cancelEdit();
      return;
    }
    onSave([fields]);
    resetForm();
  };

  return (
    <Card className="p-4 space-y-3">
      <p className="font-black text-text text-sm border-b border-bdr/50 pb-2">{icon} {title}</p>

      {shown.length > 0 && (
        <div className="space-y-1">
          {shown.map(e => (
            <div key={e.id} className={`flex items-center gap-2 border rounded-lg px-3 py-1.5 ${editId === e.id ? 'bg-aqua/10 border-aqua/50' : 'bg-darkBg/60 border-bdr'}`}>
              <span className="text-base">{EV_ICON[e.event_type] ?? '•'}</span>
              <span className="text-text text-xs flex-1 truncate font-bold">
                {e.coach_id ? (nm(e.coach_name, e.coach_name_en) || '—') : (e.player_name ?? '—')}
                {e.coach_id && <span className="ms-1 text-hint text-[9px] font-normal">{tt('مدرب', 'Coach')}</span>}
              </span>
              <div className="flex items-center gap-1">
                {e.is_extra_time && <span className="text-[9px] font-bold text-teal bg-teal/10 rounded px-1">{tt('و.إ', 'ET')}</span>}
                {e.kick_order != null && <span className="text-[9px] text-hint">#{e.kick_order}</span>}
                {e.is_winning_kick && <span className="text-[9px] text-gold">★</span>}
                {e.event_type === 'missed_penalty' && (
                  <span className="text-[9px] text-hint">
                    {e.penalty_outcome === 'off_target'
                      ? tt('خارج المرمى', 'Off target')
                      : `🧤 ${e.keeper_name ?? tt('الحارس', 'Keeper')}`}
                  </span>
                )}
              </div>
              <span className="text-[11px] text-hint tabular-nums">
                {(e.team_id === m.home_team_id ? homeName : awayName).slice(0, 8)}
                {e.minute != null && ` · ${e.minute}'`}
              </span>
              <button onClick={() => startEdit(e)} className="text-aqua hover:underline text-[11px] font-bold shrink-0">{tt('تعديل', 'Edit')}</button>
              <button onClick={() => onRemove(e.id)} className="text-hint hover:text-loss text-xs shrink-0">✕</button>
            </div>
          ))}
        </div>
      )}

      <div className="border-t border-bdr/50 pt-3 space-y-2">
        {editId != null && (
          <div className="flex items-center justify-between">
            <span className="text-aqua text-[11px] font-bold">✎ {tt('تعديل', 'Editing')}</span>
            <button onClick={cancelEdit} className="text-hint hover:text-text text-[11px] font-bold">{tt('إلغاء التعديل', 'Cancel edit')}</button>
          </div>
        )}
        {isCardSection && coaches && (
          <div className="flex gap-2">
            <button onClick={() => { setSubject('player'); setEvCoach(''); }}
              className={`text-xs px-3 py-1 rounded-full font-bold border transition-colors ${subject === 'player' ? 'bg-aqua text-on-accent border-aqua' : 'border-bdr text-hint hover:text-text'}`}>
              {tt('لاعب', 'Player')}
            </button>
            <button onClick={() => { setSubject('coach'); setEvPlayer(''); }}
              className={`text-xs px-3 py-1 rounded-full font-bold border transition-colors ${subject === 'coach' ? 'bg-teal text-on-accent border-teal' : 'border-bdr text-hint hover:text-text'}`}>
              {tt('مدرب', 'Coach')}
            </button>
          </div>
        )}
        <div className="grid grid-cols-2 gap-2">
          <Field label={tt('النوع', 'Type')}>
            <select value={evType} onChange={e => setEvType(e.target.value)} className={inputCls}>
              {types.map(t => {
                const [ar, en] = EV_LABEL_AR[t] ?? [t, t];
                return <option key={t} value={t}>{EV_ICON[t]} {tt(ar, en)}</option>;
              })}
            </select>
          </Field>
          <Field label={tt('الفريق', 'Team')}>
            <select value={evTeam} onChange={e => { setEvTeam(e.target.value); setEvPlayer(''); setEvCoach(''); setEvKeeper(''); }} className={inputCls}>
              <option value={m.home_team_id}>{homeName}</option>
              <option value={m.away_team_id}>{awayName}</option>
            </select>
          </Field>
          {isCardSection && subject === 'coach' ? (
            <Field label={tt('المدرب', 'Coach')}>
              <select value={evCoach} onChange={e => setEvCoach(e.target.value)} className={inputCls}>
                <option value="">—</option>
                {((coaches ?? {})[teamId] ?? []).map(c => (
                  <option key={c.id} value={String(c.id)}>{nm(c.name, c.name_en)}</option>
                ))}
                {formerCoach && (
                  <option value={String(formerCoach.id)}>{nm(formerCoach.name, formerCoach.name_en)}</option>
                )}
              </select>
            </Field>
          ) : (
            <Field label={tt('اللاعب', 'Player')}>
              <select value={evPlayer} onChange={e => setEvPlayer(e.target.value)} className={inputCls}>
                <option value="">—</option>
                {roster.map(p => <option key={p.player_id} value={String(p.player_id)}>{p.player_name}</option>)}
              </select>
            </Field>
          )}
          <Field label={tt("الدقيقة", "Minute")}>
            <input type="number" value={evMinute} onChange={e => setEvMinute(e.target.value)} min={1} max={120} placeholder="45" className={inputCls} />
          </Field>
        </div>
        <div className="flex flex-wrap gap-4">
          {(matchCanHaveET(m) || isEvET) && (
          <label className="flex items-center gap-1.5 text-[11px] text-teal font-bold cursor-pointer">
            <input type="checkbox" checked={isEvET} onChange={e => setIsEvET(e.target.checked)} />
            {tt('في الوقت الإضافي', 'Extra time')}
          </label>
          )}
          {isPenSection && (
            <label className="flex items-center gap-1.5 text-[11px] text-gold font-bold cursor-pointer">
              <input type="checkbox" checked={isWinningKick} onChange={e => setIsWinningKick(e.target.checked)} />
              {tt('الضربة الحاسمة', 'Winning kick')}
            </label>
          )}
        </div>
        {isMissSection && (
          <div className="grid grid-cols-2 gap-2">
            <Field label={tt('كيف ضاعت', 'How')}>
              <select value={outcome} onChange={e => setOutcome(e.target.value as 'saved' | 'off_target')} className={inputCls}>
                <option value="saved">🧤 {tt('تصدّى لها الحارس', 'Saved')}</option>
                <option value="off_target">↗ {tt('خارج المرمى / القائم', 'Off target / post')}</option>
              </select>
            </Field>
            {outcome === 'saved' && (
              <Field label={tt('الحارس (اختياري)', 'Keeper (optional)')}>
                <select value={evKeeper} onChange={e => setEvKeeper(e.target.value)} className={inputCls}>
                  <option value="">—</option>
                  {keepers.map(p => <option key={p.player_id} value={String(p.player_id)}>{p.player_name}</option>)}
                </select>
              </Field>
            )}
          </div>
        )}
        {isPenSection && (
          <Field label={tt('ترتيب الضربة', 'Kick order')}>
            <input type="number" value={kickOrder} onChange={e => setKickOrder(e.target.value)}
              min={1} max={20} placeholder="1" className={inputCls} />
          </Field>
        )}
        <button onClick={save} disabled={saving || (isCardSection && subject === 'coach' ? !evCoach : !evPlayer)}
          className="w-full bg-aqua text-on-accent text-xs font-bold rounded-lg py-2.5 disabled:opacity-50">
          {ok ? '✓' : saving ? tt('…', '…') : editId != null ? tt('حفظ التعديل', 'Save edit') : tt('حفظ', 'Save')}
        </button>
      </div>
    </Card>
  );
}

/** When each of a team's players was sent off: a red, a second yellow, or his
 *  second plain yellow. The value is that card's minute (null when it has
 *  none). Mirrors the backend's _sent_off_minutes. */
function sentOffMinutes(events: TMatchEvent[], teamId: number): Map<number, number | null> {
  const out = new Map<number, number | null>();
  const yellows = new Map<number, number>();
  const cards = events
    .filter(e => e.team_id === teamId && e.player_id != null && e.coach_id == null
      && (e.event_type === 'yellow' || e.event_type === 'second_yellow' || e.event_type === 'red'))
    // Read in time order (no minute last), so "second yellow" means the later one.
    .sort((a, b) => (a.minute ?? 999) - (b.minute ?? 999));
  for (const e of cards) {
    const pid = e.player_id!;
    if (out.has(pid)) continue;
    if (e.event_type === 'yellow') {
      const n = (yellows.get(pid) ?? 0) + 1;
      yellows.set(pid, n);
      if (n < 2) continue;
    }
    out.set(pid, e.minute);
  }
  return out;
}

// A substitution is one action: pick who comes off and who comes on together,
// then save the matching out + in events in a single click (like youthscores).
// The two pickers are filtered so the organizer can only pick a legal swap —
// "out" lists players on the pitch, "in" lists bench players who haven't played,
// so a player who has left can never be chosen again.
function SubSection({ events, m, lineups, onRemove, onReplace, onSave, saving, ok, tt }: {
  events: TMatchEvent[]; m: TMatch; lineups: TLineup[];
  onRemove: (ids: number[]) => void;
  onReplace: (list: TMatchEvent[]) => void;
  onSave: (bare: Omit<TMatchEvent, 'id' | 'match_id' | 'related_event_id'>[]) => void;
  saving: boolean; ok: boolean;
  tt: (ar: string, en: string) => string;
}) {
  const nm = useName();
  const homeName = nm(m.home_team_name, m.home_team_name_en);
  const awayName = nm(m.away_team_name, m.away_team_name_en);

  const [evTeam, setEvTeam] = useState(String(m.home_team_id));
  const [outPlayer, setOutPlayer] = useState('');
  const [inPlayer, setInPlayer] = useState('');
  const [evMinute, setEvMinute] = useState('');
  const [isEvET, setIsEvET] = useState(false);

  // Every known player of a team (lineup squad + anyone already named in an
  // event) — the pool the inline edit pickers draw from.
  const teamOptions = (tid: number) => {
    const map = new Map<number, string>();
    (lineups.find(l => l.team_id === tid)?.slots ?? [])
      .filter(s => s.player_id != null)
      .forEach(s => map.set(s.player_id!, s.player_name ?? ''));
    events.filter(e => e.team_id === tid && e.player_id != null)
      .forEach(e => { if (!map.has(e.player_id!)) map.set(e.player_id!, e.player_name ?? ''); });
    return [...map.entries()].map(([player_id, player_name]) => ({ player_id, player_name }));
  };

  // Edit a recorded substitution by loading it into the form below — change who
  // went off/on, the team, or the minute. Save replaces the paired events.
  const [editInId, setEditInId] = useState<number | null>(null);
  const [editOutId, setEditOutId] = useState<number | null>(null);
  const editing = editInId != null || editOutId != null;
  const cancelEdit = () => {
    setEditInId(null); setEditOutId(null);
    setOutPlayer(''); setInPlayer(''); setEvMinute(''); setIsEvET(false);
  };
  const startEdit = (inEv: TMatchEvent | null, outEv?: TMatchEvent) => {
    const anchor = inEv ?? outEv!;
    setEvTeam(String(anchor.team_id ?? m.home_team_id));
    setInPlayer(inEv?.player_id != null ? String(inEv.player_id) : '');
    setOutPlayer(outEv?.player_id != null ? String(outEv.player_id) : '');
    setEvMinute(anchor.minute != null ? String(anchor.minute) : '');
    setIsEvET(anchor.is_extra_time);
    setEditInId(inEv?.id ?? null);
    setEditOutId(outEv?.id ?? null);
  };

  const teamId = Number(evTeam);
  const slots = (lineups.find(l => l.team_id === teamId)?.slots ?? []).filter(s => s.player_id != null);
  const hasLineup = slots.length > 0;

  // Name lookup across the lineup slots and any already-recorded sub events.
  const nameById = new Map<number, string>();
  slots.forEach(s => nameById.set(s.player_id!, s.player_name ?? ''));
  events.filter(e => e.team_id === teamId && e.player_id != null)
    .forEach(e => { if (!nameById.has(e.player_id!)) nameById.set(e.player_id!, e.player_name ?? ''); });

  const starterIds = new Set(slots.filter(s => !s.is_substitute).map(s => s.player_id!));
  const benchIds = slots.filter(s => s.is_substitute).map(s => s.player_id!);
  const subbedOut = new Set(events.filter(e => e.team_id === teamId && e.event_type === 'substitution_out' && e.player_id != null).map(e => e.player_id!));
  const subbedIn = new Set(events.filter(e => e.team_id === teamId && e.event_type === 'substitution_in' && e.player_id != null).map(e => e.player_id!));

  // A player sent off (red, second yellow, or two yellows entered separately)
  // can no longer go off or come on. Minute-aware, since events are often
  // entered out of order: a card in the 80th doesn't bar him from a sub in
  // the 60th. A missing minute on either side counts as already sent off.
  const sentOffAt = sentOffMinutes(events, teamId);
  const subMinute = evMinute ? Number(evMinute) : null;
  const sentOff = (id: number) => {
    if (!sentOffAt.has(id)) return false;
    const at = sentOffAt.get(id)!;
    return subMinute == null || at == null || subMinute >= at;
  };

  // Out: anyone currently on the pitch — a starter or a player who came on —
  // who hasn't already been taken off or sent off.
  const outOptions = [...new Set([...starterIds, ...subbedIn])]
    .filter(id => !subbedOut.has(id) && !sentOff(id))
    .map(id => ({ player_id: id, player_name: nameById.get(id) ?? '' }));
  // In: bench players who haven't played yet (not on, not already taken off,
  // not sent off from the bench).
  const inOptions = benchIds
    .filter(id => !subbedIn.has(id) && !subbedOut.has(id) && !sentOff(id))
    .map(id => ({ player_id: id, player_name: nameById.get(id) ?? '' }));

  // While editing, the pickers show the whole squad (the sub's own players are
  // excluded from the add-form's legal-swap filters above); adding keeps them.
  // Sent-off players are left out there too, except whoever this sub already
  // names, so an old entry can still be opened and corrected.
  const editable = (id: number, current: string) => !sentOff(id) || String(id) === current;
  const outChoices = editing ? teamOptions(teamId).filter(p => editable(p.player_id, outPlayer)) : outOptions;
  const inChoices = editing ? teamOptions(teamId).filter(p => editable(p.player_id, inPlayer)) : inOptions;
  // Typing a later minute can make a picked player ineligible (sent off by
  // then); drop the pick rather than keep sending a name the list no longer shows.
  const outGone = !editing && outPlayer !== '' && !outChoices.some(p => String(p.player_id) === outPlayer);
  const inGone = !editing && inPlayer !== '' && !inChoices.some(p => String(p.player_id) === inPlayer);
  useEffect(() => {
    if (outGone) setOutPlayer('');
    if (inGone) setInPlayer('');
  }, [outGone, inGone]);

  // Pair recorded in/out events for display (by team + minute, as elsewhere).
  const consumed = new Set<number>();
  const pairs = events.filter(e => e.event_type === 'substitution_in').map(inEv => {
    const outEv = events.find(o => o.event_type === 'substitution_out'
      && o.team_id === inEv.team_id && o.minute === inEv.minute && !consumed.has(o.id));
    if (outEv) consumed.add(outEv.id);
    return { inEv, outEv };
  });
  // Any out with no matching in (e.g. legacy one-sided entries) still shows.
  const orphanOuts = events.filter(e => e.event_type === 'substitution_out' && !consumed.has(e.id));

  const save = () => {
    if (!outPlayer) return;
    if (!editing && !inPlayer) return;
    const minute = evMinute ? Number(evMinute) : null;
    const opts = teamOptions(teamId);
    const nameFor = (pid: number) => opts.find(p => p.player_id === pid)?.player_name ?? nameById.get(pid) ?? '';
    if (editing) {
      // Replace this sub's in/out events (new players / team / minute). The "in"
      // is optional so a one-sided "out" can be fixed without inventing one.
      const base = events.filter(e => e.id !== editInId && e.id !== editOutId);
      const list: TMatchEvent[] = [...base, {
        id: editOutId ?? Date.now(), match_id: m.id, related_event_id: null,
        event_type: 'substitution_out', team_id: teamId,
        player_id: Number(outPlayer), player_name: nameFor(Number(outPlayer)),
        player_name_en: null, coach_id: null, coach_name: null, coach_name_en: null, minute,
        is_extra_time: isEvET, is_own_goal: false, is_penalty: false, kick_order: null, is_winning_kick: false,
      }];
      if (inPlayer) list.push({
        id: editInId ?? Date.now() + 1, match_id: m.id, related_event_id: null,
        event_type: 'substitution_in', team_id: teamId,
        player_id: Number(inPlayer), player_name: nameFor(Number(inPlayer)),
        player_name_en: null, coach_id: null, coach_name: null, coach_name_en: null, minute,
        is_extra_time: isEvET, is_own_goal: false, is_penalty: false, kick_order: null, is_winning_kick: false,
      });
      onReplace(list);
      cancelEdit();
      return;
    }
    const mk = (type: EvType, pid: number): Omit<TMatchEvent, 'id' | 'match_id' | 'related_event_id'> => ({
      event_type: type, team_id: teamId, player_id: pid, player_name: nameById.get(pid) ?? '',
      player_name_en: null, coach_id: null, coach_name: null, coach_name_en: null,
      minute, is_extra_time: isEvET, is_own_goal: false, is_penalty: false,
      kick_order: null, is_winning_kick: false,
    });
    onSave([mk('substitution_out', Number(outPlayer)), mk('substitution_in', Number(inPlayer))]);
    setOutPlayer(''); setInPlayer(''); setEvMinute(''); setIsEvET(false);
  };

  const teamName = (tid: number | null) => (tid === m.home_team_id ? homeName : awayName);

  return (
    <Card className="p-4 space-y-3">
      <p className="font-black text-text text-sm border-b border-bdr/50 pb-2">🔁 {tt('التبديلات', 'Substitutions')}</p>

      {(pairs.length > 0 || orphanOuts.length > 0) && (
        <div className="space-y-1">
          {pairs.map(({ inEv, outEv }) => (
            <div key={inEv.id} className={`flex items-center gap-2 border rounded-lg px-3 py-1.5 ${editInId === inEv.id ? 'bg-aqua/10 border-aqua/50' : 'bg-darkBg/60 border-bdr'}`}>
              <span className="text-base">🔁</span>
              <div className="flex-1 min-w-0">
                <p className="text-win text-xs font-bold truncate">⬆ {inEv.player_name}</p>
                {outEv && <p className="text-loss text-[11px] font-bold truncate">⬇ {outEv.player_name}</p>}
              </div>
              {inEv.is_extra_time && <span className="text-[9px] font-bold text-teal bg-teal/10 rounded px-1">{tt('و.إ', 'ET')}</span>}
              <span className="text-[11px] text-hint tabular-nums">
                {teamName(inEv.team_id).slice(0, 8)}
                {inEv.minute != null && ` · ${inEv.minute}'`}
              </span>
              <button onClick={() => startEdit(inEv, outEv)} className="text-aqua hover:underline text-[11px] font-bold shrink-0">{tt('تعديل', 'Edit')}</button>
              <button onClick={() => onRemove([inEv.id, outEv?.id].filter((x): x is number => x != null))}
                className="text-hint hover:text-loss text-xs shrink-0">✕</button>
            </div>
          ))}
          {orphanOuts.map(o => (
            <div key={o.id} className={`flex items-center gap-2 border rounded-lg px-3 py-1.5 ${editOutId === o.id ? 'bg-aqua/10 border-aqua/50' : 'bg-darkBg/60 border-bdr'}`}>
              <span className="text-base">🔻</span>
              <span className="text-loss text-xs flex-1 truncate font-bold">⬇ {o.player_name}</span>
              <span className="text-[11px] text-hint tabular-nums">
                {teamName(o.team_id).slice(0, 8)}
                {o.minute != null && ` · ${o.minute}'`}
              </span>
              <button onClick={() => startEdit(null, o)} className="text-aqua hover:underline text-[11px] font-bold shrink-0">{tt('تعديل', 'Edit')}</button>
              <button onClick={() => onRemove([o.id])} className="text-hint hover:text-loss text-xs shrink-0">✕</button>
            </div>
          ))}
        </div>
      )}

      <div className="border-t border-bdr/50 pt-3 space-y-2">
        {editing && (
          <div className="flex items-center justify-between">
            <span className="text-aqua text-[11px] font-bold">✎ {tt('تعديل تبديل', 'Editing substitution')}</span>
            <button onClick={cancelEdit} className="text-hint hover:text-text text-[11px] font-bold">{tt('إلغاء التعديل', 'Cancel edit')}</button>
          </div>
        )}
        <div className="grid grid-cols-2 gap-2">
          <Field label={tt('الفريق', 'Team')}>
            <select value={evTeam} onChange={e => { setEvTeam(e.target.value); setOutPlayer(''); setInPlayer(''); }} className={inputCls}>
              <option value={m.home_team_id}>{homeName}</option>
              <option value={m.away_team_id}>{awayName}</option>
            </select>
          </Field>
          <Field label={tt('الدقيقة', 'Minute')}>
            <input type="number" value={evMinute} onChange={e => setEvMinute(e.target.value)} min={1} max={120} placeholder="45" className={inputCls} />
          </Field>
          <Field label={tt('خارج ⬇', 'Out ⬇')}>
            <select value={outPlayer} onChange={e => setOutPlayer(e.target.value)} disabled={!hasLineup && !editing} className={inputCls}>
              <option value="">—</option>
              {outChoices.map(p => <option key={p.player_id} value={String(p.player_id)}>{p.player_name}</option>)}
            </select>
          </Field>
          <Field label={tt('داخل ⬆', 'In ⬆')}>
            <select value={inPlayer} onChange={e => setInPlayer(e.target.value)} disabled={!hasLineup && !editing} className={inputCls}>
              <option value="">—</option>
              {inChoices.map(p => <option key={p.player_id} value={String(p.player_id)}>{p.player_name}</option>)}
            </select>
          </Field>
        </div>
        {(matchCanHaveET(m) || isEvET) && (
        <label className="flex items-center gap-1.5 text-[11px] text-teal font-bold cursor-pointer">
          <input type="checkbox" checked={isEvET} onChange={e => setIsEvET(e.target.checked)} />
          {tt('في الوقت الإضافي', 'Extra time')}
        </label>
        )}
        {!editing && (!hasLineup ? (
          <p className="text-hint text-[11px]">{tt('أضِف تشكيلة الفريق أولًا لتسجيل التبديلات.', 'Submit the team lineup first to record substitutions.')}</p>
        ) : inOptions.length === 0 && (
          <p className="text-hint text-[11px]">{tt('لا يوجد لاعبون على مقاعد البدلاء يمكنهم الدخول.', 'No bench players left to bring on.')}</p>
        ))}
        <button onClick={save} disabled={saving || !outPlayer || (!editing && !inPlayer)}
          className="w-full bg-aqua text-on-accent text-xs font-bold rounded-lg py-2.5 disabled:opacity-50">
          {ok ? '✓' : saving ? tt('…', '…') : editing ? tt('حفظ التعديل', 'Save edit') : tt('حفظ التبديل', 'Save substitution')}
        </button>
      </div>
    </Card>
  );
}

// ── ── ── SHARE SHEET ── ── ──
function ShareSheet({ m, onClose }: { m: TMatch; onClose: () => void }) {
  const tt = useTT();
  const nm = useName();
  const homeName = nm(m.home_team_name, m.home_team_name_en);
  const awayName = nm(m.away_team_name, m.away_team_name_en);
  const scoreText = m.home_score != null ? `${m.home_score} - ${m.away_score}` : tt('ضد', 'vs');
  const text = `${homeName} ${scoreText} ${awayName} · ${m.competition_name ?? 'tla3bny'}`;
  const url = typeof window !== 'undefined' ? window.location.href : '';
  return (
    <div className="fixed inset-0 z-[200] flex items-end" onClick={onClose}>
      <div className="absolute inset-0 bg-black/70 backdrop-blur-sm" />
      <div className="relative w-full bg-gradient-to-b from-cardBg to-cardBg2 rounded-t-3xl border-t border-bdr p-4 pb-8" onClick={e => e.stopPropagation()}>
        <div className="w-9 h-1 bg-bdr rounded-full mx-auto mb-4" />
        <p className="text-center text-hint text-sm font-bold mb-3">{tt('شارك النتيجة', 'Share result')}</p>
        <div className="rounded-2xl border border-bdr p-5 bg-gradient-to-br from-[#0c2036] to-[#0a1730] mb-4">
          <div className="flex items-center justify-between mb-3">
            <span className="text-[11px] text-hint truncate">{m.competition_name}</span>
            <span className="text-aqua font-extrabold text-xs">تلاعبني</span>
          </div>
          <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-3 text-center">
            <div className="flex flex-col items-center gap-1">
              <LogoAvatar src={m.home_logo} name={homeName} size={48} />
              <span className="text-xs font-bold text-white">{homeName}</span>
            </div>
            <span className="text-3xl font-extrabold tnum text-gold">{scoreText}</span>
            <div className="flex flex-col items-center gap-1">
              <LogoAvatar src={m.away_logo} name={awayName} size={48} />
              <span className="text-xs font-bold text-white">{awayName}</span>
            </div>
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <a href={`https://wa.me/?text=${encodeURIComponent(text + '\n' + url)}`} target="_blank" rel="noopener noreferrer"
            className="flex items-center justify-center gap-2 bg-[#25D366] text-[#053a1a] font-bold py-3 rounded-xl text-sm">
            {tt('واتساب', 'WhatsApp')}
          </a>
          <a href={`https://www.facebook.com/sharer/sharer.php?u=${encodeURIComponent(url)}`} target="_blank" rel="noopener noreferrer"
            className="flex items-center justify-center gap-2 bg-[#1877F2] text-white font-bold py-3 rounded-xl text-sm">
            {tt('فيسبوك', 'Facebook')}
          </a>
        </div>
      </div>
    </div>
  );
}

// ── ── ── MAIN CONTENT ── ── ──
type Tab = 'lineup' | 'events' | 'manage';

function MatchContent() {
  const tt = useTT();
  const nm = useName();
  const params = useSearchParams();
  const router = useRouter();
  const id = Number(params.get('id'));
  const { user, token, academy, isSuperAdmin, canAdminCompetition } = useTla3bnyAuth();
  const [m, setM] = useState<TMatch | null>(null);
  const [lineups, setLineups] = useState<TLineup[]>([]);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [tab, setTab] = useState<Tab>(() => {
    const t = params.get('tab');
    return t === 'events' || t === 'manage' ? t : 'lineup';
  });
  const [view, setView] = useState<'pitch' | 'cards'>(() =>
    params.get('view') === 'cards' ? 'cards' : 'pitch');
  const [share, setShare] = useState(false);
  // Incremented after a status-driven timer action so MatchTimer re-syncs immediately.
  const [timerSyncKey, setTimerSyncKey] = useState(0);
  // Cards → PDF: mount the printable sheet on demand only; it decodes the
  // full-size photos and opens the print dialog, then we unmount it on
  // `afterprint` so the images don't stay resident in memory.
  const [printing, setPrinting] = useState(false);
  const handleDownloadCards = useCallback(() => setPrinting(true), []);
  useEffect(() => {
    if (!printing) return;
    const done = () => setPrinting(false);
    window.addEventListener('afterprint', done);
    // Backstop so a WebView that never fires `afterprint` can't leave the
    // full-size print sheet mounted indefinitely.
    const t = setTimeout(done, 60_000);
    return () => { window.removeEventListener('afterprint', done); clearTimeout(t); };
  }, [printing]);

  const load = useCallback(() => {
    if (!id) { setLoading(false); setNotFound(true); return; }
    // Logged-in users (organizers/team managers) get a fresh no-store read so a
    // just-created match or just-saved lineup shows immediately; anonymous
    // visitors keep the fast stale-while-revalidate cached read.
    tMatch(id, token).then(setM).catch(() => setNotFound(true)).finally(() => setLoading(false));
    tMatchLineups(id, token).then(setLineups).catch(() => setLineups([]));
  }, [id, token]);

  useEffect(() => { load(); }, [load]);

  // Keep the open tab (and lineup sub-view) in the address bar so any view is
  // shareable/reopenable.
  const syncUrl = useCallback((t: Tab, v: 'pitch' | 'cards') => {
    const p = new URLSearchParams({ id: String(id) });
    if (t !== 'lineup') p.set('tab', t);
    if (t === 'lineup' && v === 'cards') p.set('view', v);
    router.replace(`/match/?${p.toString()}`, { scroll: false });
  }, [id, router]);
  const selectTab = useCallback((t: Tab) => { setTab(t); syncUrl(t, view); }, [syncUrl, view]);
  const selectView = useCallback((v: 'pitch' | 'cards') => { setView(v); syncUrl('lineup', v); }, [syncUrl]);

  if (loading) return <Spinner />;
  if (notFound || !m) return <EmptyState icon="🔍" text={tt('المباراة غير موجودة', 'Match not found')} />;

  const canManage = isSuperAdmin || canAdminCompetition(m.competition_id);
  // The academy's team list (loaded by tMe) is the authoritative source —
  // more reliable than m.home_academy_id which can be null if the relationship
  // is lazy-loaded.
  const academyTeamIds = new Set((academy?.teams ?? []).map(t => t.id));
  const canEditSide = (teamId: number) => {
    if (canManage) return true;
    if (user?.role === 'team' && user.team_id === teamId) return true;
    if (user?.role === 'academy') return academyTeamIds.has(teamId);
    return false;
  };

  const finished = m.status === 'completed' || m.status === 'finished';
  const live = m.status === 'live';
  const postponed = m.status === 'postponed';
  const cancelled = m.status === 'cancelled';
  const hasScore = m.home_score != null && m.away_score != null;
  const evs = m.events ?? [];
  const context = [m.competition_name, m.age_category, m.stage_name, m.group_name].filter(Boolean).join(' · ');

  // Tabs. Organizers/admins get a Manage tab (the old view/manage toggle) so they
  // can edit AND see the public views — including the printable cards — in one place.
  const hasLineups = lineups.some(l => l.slots.some(s => s.player_id != null));
  const hasEvents = evs.some(e => e.event_type !== 'assist' && e.event_type !== 'substitution_out');
  const tabs: { key: Tab; ar: string; en: string }[] = [
    { key: 'lineup', ar: 'التشكيلة', en: 'Lineup' },
    ...(hasEvents ? [{ key: 'events' as Tab, ar: 'الأحداث', en: 'Events' }] : []),
    ...(canManage ? [{ key: 'manage' as Tab, ar: '⚙️ الإدارة', en: '⚙️ Manage' }] : []),
  ];
  // Fall back to Lineup if the URL asks for a tab this viewer/match can't show.
  const activeTab: Tab = tabs.some(t => t.key === tab) ? tab : 'lineup';

  return (
    <div className="min-h-screen bg-darkBg pb-24">
      {/* Sticky header (+ organizer-only match stopwatch, kept in view across tabs) */}
      <div className="sticky top-0 z-30">
        <div className="bg-cardBg/90 backdrop-blur border-b border-bdr flex items-center gap-3 px-4 py-3">
          <button onClick={() => router.back()} className="text-aqua text-xl font-bold leading-none">{'‹'}</button>
          <span className="flex-1 text-aqua font-bold text-sm truncate">{context || tt('المباراة', 'Match')}</span>
          <button onClick={() => setShare(true)} className="text-gold text-lg leading-none">{'↗'}</button>
        </div>
        {canManage && token && <MatchTimer token={token} matchId={m.id} syncKey={timerSyncKey} />}
      </div>

      {/* Hero */}
      <div className="relative overflow-hidden bg-gradient-to-b from-cardBg to-cardBg2 border-b border-bdr px-4 py-8 text-center">
        <div className="absolute inset-x-0 top-0 h-32 bg-[radial-gradient(60%_100%_at_50%_0,rgb(var(--accent-rgb)/0.18),transparent_70%)] pointer-events-none" />
        <p className="relative text-hint text-xs mb-5">
          {context}{m.round ? ` · ${m.round}` : ''}
        </p>
        <div className="relative grid grid-cols-[1fr_auto_1fr] items-center gap-3">
          <Link href={`/team?id=${m.home_team_id}`} className="flex flex-col items-center gap-2 group">
            <LogoAvatar src={m.home_logo} name={nm(m.home_team_name, m.home_team_name_en)} size={64} />
            <p className="text-sm font-bold leading-tight text-center group-hover:text-aqua transition-colors">{nm(m.home_team_name, m.home_team_name_en)}</p>
          </Link>
          <div className="flex flex-col items-center gap-1 min-w-[100px]">
            {hasScore && (finished || live) ? (
              <>
              <div className="flex items-baseline gap-2 font-extrabold tnum">
                {(() => { const s = matchScoreLabel(m); return (<>
                  <span className="text-5xl text-text" style={{ textShadow: '0 0 30px rgb(var(--accent-rgb)/0.3)' }}>{s.home}</span>
                  <span className="text-2xl text-hint">-</span>
                  <span className="text-5xl text-text">{s.away}</span>
                </>); })()}
              </div>
              {m.home_score_pen != null && (
                <span className="text-[11px] font-bold text-gold tabular-nums">
                  {tt(`${m.home_score_et}-${m.away_score_et} بعد الوقت الإضافي · ضربات الجزاء`,
                      `${m.home_score_et}-${m.away_score_et} a.e.t. · on penalties`)}
                </span>
              )}
              {m.home_score_et != null && m.home_score_pen == null && (
                <span className="text-[11px] font-bold text-teal tabular-nums">
                  {tt(`${m.home_score}-${m.away_score} في الوقت الأصلي · بعد وقت إضافي`,
                      `${m.home_score}-${m.away_score} FT · a.e.t.`)}
                </span>
              )}
              </>
            ) : (
              <span className="text-aqua font-extrabold text-2xl tnum">{m.time || '--:--'}</span>
            )}
            <span className={`mt-1 text-[11px] font-bold px-3 py-0.5 rounded-full ${live ? 'bg-loss/20 text-loss' : finished ? 'bg-win/15 text-win border border-win/30' : postponed ? 'bg-gold/15 text-gold' : cancelled ? 'bg-loss/15 text-loss' : 'bg-cardBg2 text-hint'}`}>
              {live ? tt('● مباشرة', '● LIVE') : finished ? tt('انتهت', 'FT') : postponed ? tt('مؤجلة', 'Postponed') : cancelled ? tt('ملغاة', 'Cancelled') : (m.date ?? tt('مجدولة', 'TBD'))}
            </span>
          </div>
          <Link href={`/team?id=${m.away_team_id}`} className="flex flex-col items-center gap-2 group">
            <LogoAvatar src={m.away_logo} name={nm(m.away_team_name, m.away_team_name_en)} size={64} />
            <p className="text-sm font-bold leading-tight text-center group-hover:text-aqua transition-colors">{nm(m.away_team_name, m.away_team_name_en)}</p>
          </Link>
        </div>
        {m.venue && <p className="relative text-hint text-[11px] mt-4">🏟️ {m.venue}</p>}
        {m.date && (m.status === 'scheduled' || m.status === 'live') && (
          // A dated upcoming match → an .ics the browser hands to the calendar app.
          <a href={`${T_BASE}/matches/${m.id}/calendar.ics`}
            className="relative inline-flex items-center gap-1 mt-3 text-[11px] font-bold text-aqua border border-aqua/40 rounded-lg px-2.5 py-1 hover:bg-aqua/10 transition-colors">
            📅 {tt('أضِف إلى التقويم', 'Add to calendar')}
          </a>
        )}
        {(m.player_of_match ?? []).length > 0 && (
          <div className="relative text-gold text-[11px] font-bold mt-1">
            <span>🎖️ {tt('رجل المباراة', 'Player of the match')}</span>
            {m.player_of_match!.map(p => (
              <p key={p.player_id}>{nm(p.player_name, p.player_name_en)}</p>
            ))}
          </div>
        )}
        {m.note && (
          <p className="relative text-gold text-[11px] mt-2 mx-auto max-w-md leading-relaxed bg-gold/10 border border-gold/30 rounded-lg px-3 py-2">
            📝 {m.note}
          </p>
        )}
      </div>

      {/* Tabs (Lineup / Events / Manage) — Manage shows only for organizers */}
      <div className="flex items-center gap-1 border-b border-bdr overflow-x-auto no-scrollbar px-4 bg-cardBg/50">
        {tabs.map(t => (
          <button key={t.key} onClick={() => selectTab(t.key)}
            className={`px-3 py-2.5 text-sm font-bold border-b-2 -mb-px whitespace-nowrap transition-colors ${activeTab === t.key ? 'border-aqua text-aqua' : 'border-transparent text-teal'}`}>
            {tt(t.ar, t.en)}
          </button>
        ))}
      </div>

      {activeTab === 'manage' && canManage && token ? (
        <AdminPanel
          token={token} m={m} lineups={lineups}
          onUpdate={updated => { setM(updated); }}
          onLineupsUpdate={load}
          onTimerSync={() => setTimerSyncKey(k => k + 1)}
        />
      ) : (
        <div className="p-4">
          {activeTab === 'events'
            ? <EventsTab m={m} />
            : <LineupTab m={m} lineups={lineups} canEdit={canEditSide}
                view={view} onView={selectView} canViewCards={canManage} canDownload={canManage}
                onDownload={handleDownloadCards} downloading={printing} />}
        </div>
      )}

      {/* Off-screen printable cards — mounted only while printing (revealed by
          the print CSS), then unmounted on `afterprint`. */}
      {printing && canManage && hasLineups && <PrintableCards m={m} lineups={lineups} nm={nm} />}

      {share && <ShareSheet m={m} onClose={() => setShare(false)} />}
    </div>
  );
}

export default function MatchPage() {
  return <Suspense fallback={<Spinner />}><MatchContent /></Suspense>;
}
