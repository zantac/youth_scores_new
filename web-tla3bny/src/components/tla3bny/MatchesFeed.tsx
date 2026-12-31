'use client';
import { Fragment, useEffect, useMemo, useRef, useState, useLayoutEffect } from 'react';
import Link from 'next/link';
import { tMatches, type TMatch, type TAd } from '@/lib/tla3bnyApi';
import { useApp } from '@/context/AppContext';
import { useTla3bnyAuth } from '@/context/Tla3bnyAuthContext';
import { formatMatchDate, matchCountLabel, shiftDay, todayStr, isKickoffTbd } from '@/lib/utils';
import Spinner from '@/components/ui/Spinner';
import MatchRow from './MatchRow';
import { AdStrip } from './AdCard';
import { EmptyState, useTT } from './kit';

/**
 * The home matches feed, built the way youthscores builds it: a window of
 * fixtures straddling today — older above, newer below — grouped by date, with
 * each day a single flat list sorted by kickoff time. The nearest date is
 * scrolled to on first paint and "older / newer" buttons widen the window.
 */

const STEP = 200; // matches pulled per direction per "load more"
const TBD_LIMIT = 300; // dateless fixtures: a postponed round or two, not paged

// Dateless fixtures still to be played (a stray dateless result stays out of
// the "date not set yet" section).
const unplayed = (ms: TMatch[]) =>
  ms.filter(m => !['completed', 'finished', 'cancelled'].includes(m.status));

// "Updated just now" / "Updated 5 min ago", for the pill above the list.
function updatedLabel(at: number, tt: (ar: string, en: string) => string): string {
  const min = Math.floor((Date.now() - at) / 60_000);
  return min < 1 ? tt('تم التحديث الآن', 'Updated just now') : tt(`تم التحديث منذ ${min} د`, `Updated ${min} min ago`);
}

// One day of the feed: a flat list of its matches, ordered by kickoff time.
interface DateGroup {
  date: string;
  matches: TMatch[];
}

// How many of a day's matches to show before the sponsor strip. The feed opens
// scrolled to a day's header, so placing the strip a few matches in keeps it on
// that first screen — the user sees it without scrolling — while still sitting
// *between* matches rather than above them.
const AD_AFTER_MATCHES = 3;

// Group into one flat list per day, each day sorted by kickoff time ascending.
// Timeless (TBD) fixtures sort last. Array.sort is stable (ES2019+), so equal
// times — and the whole TBD cluster — keep the server order (date, id).
function groupByDateSortedByTime(matches: TMatch[]): DateGroup[] {
  const dates: DateGroup[] = [];
  const dateIdx = new Map<string, DateGroup>();
  for (const m of matches) {
    if (!m.date) continue;
    let dg = dateIdx.get(m.date);
    if (!dg) { dg = { date: m.date, matches: [] }; dateIdx.set(m.date, dg); dates.push(dg); }
    dg.matches.push(m);
  }
  for (const dg of dates) {
    dg.matches.sort((a, b) => {
      const aNo = isKickoffTbd(a.time), bNo = isKickoffTbd(b.time);
      if (aNo || bNo) return aNo === bNo ? 0 : aNo ? 1 : -1;  // TBD after timed
      return (a.time ?? '') < (b.time ?? '') ? -1 : (a.time ?? '') > (b.time ?? '') ? 1 : 0;
    });
  }
  return dates;
}

// The sub-competition a match belongs to, as a stable key: its sub-competition
// (cage) id, or the mother competition for legacy matches with no cage link.
function subCompKey(m: TMatch): string {
  return m.competition_age_id != null ? `cage${m.competition_age_id}` : `comp${m.competition_id}`;
}

// A match's kickoff as an epoch ms, for finding the one nearest to "now". A
// timeless (TBD) fixture is pinned to the end of its day so it never counts as
// the next kickoff ahead of a real one; a dateless match sinks to the very end.
function kickoffTs(m: TMatch): number {
  if (!m.date) return Number.POSITIVE_INFINITY;
  const [y, mo, d] = m.date.split('-').map(Number);
  const [h, mi] = isKickoffTbd(m.time) ? [23, 59] : (m.time ?? '').split(':').map(Number);
  return new Date(y, (mo ?? 1) - 1, d, h || 0, mi || 0).getTime();
}

export default function MatchesFeed({ ads = [] }: { ads?: TAd[] }) {
  const tt = useTT();
  const { locale } = useApp();
  // A logged-in organizer/academy reads with their token, which the API serves
  // no-store — so their own edits (a match going live, a result) show the
  // moment they come back to the feed, instead of the public 30s HTTP cache.
  const { token } = useTla3bnyAuth();

  // Resolved on the client: a static export has no idea what "today" is at
  // build time.
  const [today, setToday] = useState<string | null>(null);
  useEffect(() => { setToday(todayStr()); }, []);
  // When the matches were last fetched, for the "updated N min ago" pill.
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);
  const [, setClock] = useState(0);  // re-render the pill's relative time
  useEffect(() => {
    const id = setInterval(() => setClock(n => n + 1), 30_000);
    return () => clearInterval(id);
  }, []);

  const [past, setPast] = useState<TMatch[]>([]);      // before today, newest first
  const [future, setFuture] = useState<TMatch[]>([]);  // today onwards, soonest first
  // Fixtures with no date yet (a postponed round): no from/to window reaches
  // them, so they're fetched apart and listed after the dated ones.
  const [tbd, setTbd] = useState<TMatch[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [pastLimit, setPastLimit] = useState(STEP);
  const [futureLimit, setFutureLimit] = useState(STEP);

  useEffect(() => {
    if (!today) return;
    let alive = true;
    setLoading(true); setError(false);
    Promise.all([
      tMatches({ from: today, order: 'asc', limit: futureLimit }, token),
      tMatches({ to: shiftDay(today, -1), limit: pastLimit }, token),
      tMatches({ tbd: 1, limit: TBD_LIMIT }, token),
    ])
      .then(([f, p, n]) => { if (alive) { setFuture(f); setPast(p); setTbd(unplayed(n)); setUpdatedAt(Date.now()); } })
      .catch(() => { if (alive) setError(true); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [today, pastLimit, futureLimit, token]);

  // Live auto-refresh: while a today fixture is still unfinished, quietly
  // re-fetch every 45s (no spinner, no scroll jump) so scores stay current
  // without a manual reload; also refresh whenever the tab regains focus.
  // Mirrors the youthscores home feed.
  const hasLiveToday = useMemo(
    () => !!today && future.some(m => m.date === today && m.status !== 'completed' && m.status !== 'finished'),
    [future, today],
  );
  // The latest quiet refetch, kept for pull-to-refresh and the "updated" pill.
  const refetchRef = useRef<(() => Promise<void>) | null>(null);
  useEffect(() => {
    if (!today) return;
    const refetch = () => Promise.all([
      tMatches({ from: today, order: 'asc', limit: futureLimit }, token),
      tMatches({ to: shiftDay(today, -1), limit: pastLimit }, token),
      tMatches({ tbd: 1, limit: TBD_LIMIT }, token),
    ]).then(([f, p, n]) => { setFuture(f); setPast(p); setTbd(unplayed(n)); setUpdatedAt(Date.now()); }).catch(() => {});
    refetchRef.current = refetch;
    const onVisible = () => { if (document.visibilityState === 'visible') refetch(); };
    document.addEventListener('visibilitychange', onVisible);
    const id = hasLiveToday ? setInterval(refetch, 45000) : undefined;
    return () => {
      document.removeEventListener('visibilitychange', onVisible);
      if (id) clearInterval(id);
    };
  }, [today, futureLimit, pastLimit, hasLiveToday, token]);

  // Ascending: oldest → today → newest.
  const ascending = useMemo(() => [...past].reverse().concat(future), [past, future]);
  const dateGroups = useMemo(() => groupByDateSortedByTime(ascending), [ascending]);

  // The single match to land on: one that's live right now, else the next about
  // to kick off, else (everything played) the most recent. Scrolling to this —
  // rather than the day header — puts the match nearest in time on screen, not
  // just the top of today. Display order is oldest→newest, each day by kickoff,
  // so the first match at/after now is the next one up.
  const anchorMatchId = useMemo<number | null>(() => {
    const ordered = dateGroups.flatMap(dg => dg.matches);
    if (ordered.length === 0) return tbd[0]?.id ?? null;
    const now = Date.now();
    const live = ordered.find(m => m.status === 'live');
    if (live) return live.id;
    const next = ordered.find(m => kickoffTs(m) >= now);
    // Nothing dated ahead but a postponed round waits: land on it.
    return (next ?? tbd[0] ?? ordered[ordered.length - 1]).id;
  }, [dateGroups, tbd]);

  // Land on the nearest match after the first load, and keep it centred for a
  // brief settle window: content above the feed renders late (the news section
  // and its images, team logos, ad strips), each shift nudging the anchor — a
  // single scroll would leave the view parked on older matches. Stop the instant
  // the user takes over, and never re-centre on later refreshes.
  const anchorRef = useRef<HTMLDivElement | null>(null);
  const scrollLocked = useRef(false);
  useEffect(() => {
    if (scrollLocked.current || loading || anchorMatchId == null) return;
    const lock = () => { scrollLocked.current = true; };
    const opts: AddEventListenerOptions = { passive: true };
    window.addEventListener('wheel', lock, opts);
    window.addEventListener('touchmove', lock, opts);
    window.addEventListener('keydown', lock);
    let frame = 0;
    let raf = 0;
    const tick = () => {
      if (scrollLocked.current) return;
      anchorRef.current?.scrollIntoView({ block: 'start' });
      // ~0.75s at 60fps — long enough for the news block and images to settle.
      if (++frame < 45) raf = requestAnimationFrame(tick);
      else scrollLocked.current = true;
    };
    raf = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('wheel', lock, opts);
      window.removeEventListener('touchmove', lock, opts);
      window.removeEventListener('keydown', lock);
    };
  }, [loading, anchorMatchId]);

  // Floating date chip (as on youthscores): once a day's big header has scrolled
  // up under the top bar, the chip in the upper corner names the day being
  // scrolled through. `pinRef` is a zero-height sticky line just below the top
  // bar; its top is the line a header must pass. Being sticky inside the feed,
  // it leaves with the feed.
  const pinRef = useRef<HTMLDivElement | null>(null);
  const dayHeaderEls = useRef(new Map<string, HTMLElement>());
  const [floatDate, setFloatDate] = useState<string | null>(null);
  useEffect(() => {
    let raf = 0;
    const update = () => {
      raf = 0;
      const line = pinRef.current?.getBoundingClientRect().top ?? 0;
      let current: string | null = null;
      for (const dg of dateGroups) {
        const el = dayHeaderEls.current.get(dg.date);
        if (!el) continue;
        if (el.getBoundingClientRect().bottom <= line) current = dg.date;
        else break;  // headers run in date order
      }
      setFloatDate(current);
    };
    const onScroll = () => { if (!raf) raf = requestAnimationFrame(update); };
    update();
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onScroll);
    return () => {
      if (raf) cancelAnimationFrame(raf);
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('resize', onScroll);
    };
  }, [dateGroups]);

  // "Back to today" (as on youthscores): while the anchor match (the one the
  // feed lands on) is off screen, a button jumps back to it. `todayDir` says
  // which way it lies, for the arrow; 0 = on screen (or no anchor) → hidden.
  const [todayDir, setTodayDir] = useState<-1 | 0 | 1>(0);
  useEffect(() => {
    const el = anchorRef.current;
    if (!el || loading) { setTodayDir(0); return; }
    const io = new IntersectionObserver(([e]) => {
      if (e.isIntersecting) setTodayDir(0);
      else setTodayDir(e.boundingClientRect.top < 0 ? -1 : 1);
    });
    io.observe(el);
    return () => io.disconnect();
  }, [anchorMatchId, loading]);
  const backToToday = () => anchorRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });

  // Pull to refresh: drag down from the very top of the page to re-fetch the
  // matches in place (no reload, no jump back to today). The browser's own
  // pull-to-reload is turned off on the home page so the two don't fight.
  const [pull, setPull] = useState(0);          // drag distance, px
  const [refreshing, setRefreshing] = useState(false);
  const PULL_TRIGGER = 70;
  const refreshNow = async () => {
    if (refreshing || !refetchRef.current) return;
    setRefreshing(true);
    try { await refetchRef.current(); } finally { setRefreshing(false); }
  };
  const refreshRef = useRef(refreshNow);
  refreshRef.current = refreshNow;
  useEffect(() => {
    const root = document.documentElement;
    const prev = root.style.overscrollBehaviorY;
    root.style.overscrollBehaviorY = 'contain';
    let startY: number | null = null;
    let dist = 0;
    const onStart = (e: TouchEvent) => {
      startY = window.scrollY <= 0 && e.touches.length === 1 ? e.touches[0].clientY : null;
      dist = 0;
    };
    const onMove = (e: TouchEvent) => {
      if (startY == null) return;
      if (window.scrollY > 0) { startY = null; setPull(0); return; }
      dist = Math.max(0, Math.min(110, (e.touches[0].clientY - startY) * 0.6));
      setPull(dist);
    };
    const onEnd = () => {
      if (startY != null && dist >= PULL_TRIGGER) refreshRef.current();
      startY = null; dist = 0; setPull(0);
    };
    window.addEventListener('touchstart', onStart, { passive: true });
    window.addEventListener('touchmove', onMove, { passive: true });
    window.addEventListener('touchend', onEnd);
    window.addEventListener('touchcancel', onEnd);
    return () => {
      root.style.overscrollBehaviorY = prev;
      window.removeEventListener('touchstart', onStart);
      window.removeEventListener('touchmove', onMove);
      window.removeEventListener('touchend', onEnd);
      window.removeEventListener('touchcancel', onEnd);
    };
  }, []);

  // Prepending older matches shifts everything down; keep the viewport steady.
  const pendingOlder = useRef<number | null>(null);
  useLayoutEffect(() => {
    if (pendingOlder.current == null) return;
    window.scrollBy(0, document.body.scrollHeight - pendingOlder.current);
    pendingOlder.current = null;
  }, [past]);

  const hasMoreOlder = past.length >= pastLimit;
  const hasMoreNewer = future.length >= futureLimit;
  const loadOlder = () => { pendingOlder.current = document.body.scrollHeight; setPastLimit(l => l + STEP); };

  // Flat list ordered as given. A sub-competition header (tap → its matches
  // tab) and a round sub-header are re-printed only when they change from the
  // preceding match, so a run of the same sub-competition isn't repeated.
  const renderRun = (list: TMatch[], adAfter: number) => (
    list.map((m, i) => {
      const prev = i > 0 ? list[i - 1] : null;
      const compChanged  = !prev || subCompKey(prev) !== subCompKey(m);
      const roundChanged = compChanged || (prev!.round ?? '') !== (m.round ?? '');
      // Sub-competition's own name (falling back to the age so two
      // unnamed brackets stay distinguishable).
      const subName = m.sub_competition_name || m.age_category;
      const href = `/competitions?comp=${m.competition_id}${m.competition_age_id ? `&cage=${m.competition_age_id}` : ''}&tab=matches`;
      return (
        <Fragment key={m.id}>
          {/* Scroll anchor sits just above this match (and its headers)
              so the first paint lands on the nearest match in time. */}
          {m.id === anchorMatchId && <div ref={anchorRef} aria-hidden className="scroll-mt-[7.5rem]" />}
          {compChanged && (
            <Link href={href}
              className="w-full flex items-center gap-2 bg-cardBg border border-aqua/30 rounded-xl px-3 py-2.5 active:bg-aqua/10 transition-colors">
              <span className="text-base">🏆</span>
              <span className="flex-1 min-w-0 leading-tight">
                <span className="block text-aqua font-bold text-xs truncate">{m.competition_name}</span>
                {subName && <span className="block text-teal text-[11px] truncate">{subName}</span>}
              </span>
              <span className="text-aqua text-sm shrink-0">{locale === 'ar' ? '‹' : '›'}</span>
            </Link>
          )}
          {roundChanged && m.round && (
            <div className="flex items-center gap-2 px-0.5">
              <span className="text-teal text-[11px] font-bold">{m.round}</span>
              <span className="flex-1 h-px bg-bdr/60" />
            </div>
          )}
          <MatchRow m={m} hideRound />
          {i + 1 === adAfter && <AdStrip ads={ads} className="py-1" />}
        </Fragment>
      );
    })
  );

  if (loading && ascending.length === 0) return <Spinner />;
  if (error) {
    return (
      <div className="bg-cardBg border border-bdr rounded-2xl p-6 text-center space-y-3">
        <p className="text-loss text-sm">{tt('تعذر تحميل المباريات', 'Could not load matches')}</p>
        <button onClick={() => setFutureLimit(l => l + 1)}
          className="bg-aqua text-on-accent font-bold px-6 py-2 rounded-xl text-sm">
          {tt('إعادة المحاولة', 'Retry')}
        </button>
      </div>
    );
  }
  if (dateGroups.length === 0 && tbd.length === 0) return <EmptyState icon="📅" text={tt('لا مباريات', 'No matches')} />;

  return (
    <div className="space-y-5">
      {/* 3rem + 1px = the sticky TopBar (h-12 plus its bottom border). */}
      {/* h-8 reserves a strip for the two pills at the top of the feed, so at
          rest they don't sit on the first row; once stuck it is see-through. */}
      <div ref={pinRef}
        className="sticky top-[calc(3rem_+_1px)] z-10 h-8 pointer-events-none">
        {/* When the list was last updated; tapping it refreshes. */}
        {updatedAt != null && (
          <button onClick={refreshNow} disabled={refreshing}
            className="pointer-events-auto absolute start-0 top-1.5 bg-cardBg/95 backdrop-blur border border-bdr text-hint text-[10px] px-2.5 py-1 rounded-full shadow-md active:bg-aqua/10">
            <span className={`inline-block me-1 ${refreshing ? 'animate-spin' : ''}`}>⟳</span>
            {refreshing ? tt('جاري التحديث', 'Updating') : updatedLabel(updatedAt, tt)}
          </button>
        )}
        <span aria-hidden={!floatDate} className={`absolute end-0 top-1.5 bg-cardBg/95 backdrop-blur border border-aqua/40 text-aqua text-xs font-bold px-3 py-1 rounded-full shadow-md transition-opacity duration-150 ${
          floatDate ? 'opacity-100' : 'opacity-0 pointer-events-none'}`}>
          {floatDate ? formatMatchDate(floatDate, locale) : ''}
        </span>
      </div>

      {/* Pull-to-refresh indicator, under the top bar. */}
      {(pull > 0 || refreshing) && (
        <div className="fixed top-[3.5rem] inset-x-0 z-40 flex justify-center pointer-events-none"
          style={{ transform: `translateY(${refreshing ? 0 : pull - 40}px)` }}>
          <span className="bg-cardBg border border-aqua/40 text-aqua text-xs font-bold px-3 py-1.5 rounded-full shadow-md">
            <span className={`inline-block me-1 ${refreshing ? 'animate-spin' : ''}`}
              style={refreshing ? undefined : { transform: `rotate(${pull * 3}deg)` }}>⟳</span>
            {refreshing
              ? tt('جاري التحديث', 'Updating')
              : pull >= PULL_TRIGGER ? tt('اترك للتحديث', 'Release to refresh') : tt('اسحب للتحديث', 'Pull to refresh')}
          </span>
        </div>
      )}

      {/* Back to today: a pill above the bottom nav while the landing match is off screen. */}
      {todayDir !== 0 && (
        <div className="fixed bottom-24 inset-x-0 z-40 flex justify-center pointer-events-none">
          <button onClick={backToToday}
            className="pointer-events-auto bg-aqua text-on-accent font-bold text-xs px-4 py-2 rounded-full shadow-lg active:opacity-80">
            {todayDir < 0 ? '↑' : '↓'} {tt('العودة لليوم', 'Back to today')}
          </button>
        </div>
      )}

      {hasMoreOlder && (
        <button onClick={loadOlder} disabled={loading}
          className="w-full bg-cardBg border border-aqua/30 text-aqua font-bold text-sm py-3 rounded-xl active:bg-aqua/10 disabled:opacity-50">
          {loading ? tt('جاري التحميل...', 'Loading...') : tt('↑ مباريات أقدم', '↑ Older matches')}
        </button>
      )}

      {dateGroups.map(dg => {
        const dayCount = dg.matches.length;
        // After how many of this day's matches the strip appears: a few in, or
        // the middle of a short day, but never after the last match.
        const adAfter = ads.length ? Math.min(AD_AFTER_MATCHES, Math.ceil(dayCount / 2)) : -1;
        return (
          <div key={dg.date} className="space-y-2 scroll-mt-20">
            {/* Big day divider: the day's name with its match count below. */}
            <div
              ref={el => { if (el) dayHeaderEls.current.set(dg.date, el); else dayHeaderEls.current.delete(dg.date); }}
              className="bg-cardBg/60 border border-bdr rounded-2xl py-6 px-4 text-center">
              <h3 className={`flex items-center justify-center gap-3 font-extrabold text-2xl ${dg.date === today ? 'text-aqua' : 'text-text'}`}>
                <span className="text-hint font-normal">—</span>
                {formatMatchDate(dg.date, locale)}
                <span className="text-hint font-normal">—</span>
              </h3>
              <p className="text-hint text-xs mt-1.5">{matchCountLabel(dayCount, locale)}</p>
            </div>

            {/* Flat per-day list ordered by kickoff time. A sub-competition
                header (tap → its matches tab) and a round sub-header are
                re-printed only when they change from the preceding match, so a
                run of the same sub-competition isn't repeated needlessly. */}
            {renderRun(dg.matches, adAfter)}
          </div>
        );
      })}

      {/* Dateless fixtures sit after the last dated day, so they only show
          once the newer pages are all loaded. */}
      {!hasMoreNewer && tbd.length > 0 && (
        <div className="space-y-2 scroll-mt-20">
          <div className="bg-cardBg/60 border border-bdr rounded-2xl py-6 px-4 text-center">
            <h3 className="flex items-center justify-center gap-3 font-extrabold text-2xl text-text">
              <span className="text-hint font-normal">—</span>
              {tt('الموعد لم يحدد بعد', 'Date not set yet')}
              <span className="text-hint font-normal">—</span>
            </h3>
            <p className="text-hint text-xs mt-1.5">{matchCountLabel(tbd.length, locale)}</p>
          </div>
          {renderRun(tbd, -1)}
        </div>
      )}

      {hasMoreNewer && (
        <button onClick={() => setFutureLimit(l => l + STEP)} disabled={loading}
          className="w-full bg-cardBg border border-aqua/30 text-aqua font-bold text-sm py-3 rounded-xl active:bg-aqua/10 disabled:opacity-50">
          {loading ? tt('جاري التحميل...', 'Loading...') : tt('↓ مباريات أحدث', '↓ Newer matches')}
        </button>
      )}
    </div>
  );
}
