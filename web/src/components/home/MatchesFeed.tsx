'use client';
import { useState, useEffect, useMemo, useRef, useLayoutEffect, Fragment } from 'react';
import { fetchAllMatches } from '@/lib/api';
import EntityLink from '@/components/ui/EntityLink';
import { formatMatchDate, matchCountLabel, todayStr, localize, adIsLive, groupLabel, isKickoffTbd } from '@/lib/utils';
import MatchCard from '@/components/competition/MatchCard';
import FeedAdCard from '@/components/ui/FeedAdCard';
import FeedAdRail from '@/components/ui/FeedAdRail';
import { useApp } from '@/context/AppContext';
import { followedCompetitions, followedTeams } from '@/lib/notifications';
import type { HomeMatch, AdItem } from '@/lib/types';
import { toMatch, toTeam } from '@/lib/homeMatch';

interface DateGroup {
  date: string;
  matches: HomeMatch[];   // one flat list per day, ordered by kickoff time
}

// Group into one flat list per day, each day sorted by kickoff time ascending.
// Timeless (TBD) fixtures sort last. Array.sort is stable (ES2019+), so equal
// times — and the whole TBD cluster — keep the server order (match_date, id).
function groupByDateSortedByTime(matches: HomeMatch[]): DateGroup[] {
  const dates: DateGroup[] = [];
  const dateIdx = new Map<string, DateGroup>();
  for (const m of matches) {
    let dg = dateIdx.get(m.date);
    if (!dg) { dg = { date: m.date, matches: [] }; dateIdx.set(m.date, dg); dates.push(dg); }
    dg.matches.push(m);
  }
  for (const dg of dates) {
    dg.matches.sort((a, b) => {
      const aNo = isKickoffTbd(a.time), bNo = isKickoffTbd(b.time);
      if (aNo || bNo) return aNo === bNo ? 0 : aNo ? 1 : -1;  // TBD after timed
      return a.time < b.time ? -1 : a.time > b.time ? 1 : 0;
    });
  }
  return dates;
}

// A match's kickoff as epoch ms, for finding the one nearest to "now". A timeless
// (TBD) fixture is pinned to end-of-day so it never counts as the next kickoff
// ahead of a real one; a dateless match sinks to the very end.
function kickoffTs(m: HomeMatch): number {
  if (!m.date) return Number.POSITIVE_INFINITY;
  const [y, mo, d] = m.date.split('-').map(Number);
  const [h, mi] = isKickoffTbd(m.time) ? [23, 59] : (m.time || '').split(':').map(Number);
  return new Date(y, (mo ?? 1) - 1, d, h || 0, mi || 0).getTime();
}

function shiftDay(dateStr: string, days: number): string {
  const d = new Date(dateStr + 'T00:00:00');
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

const STEP = 300;

// "Updated just now" / "Updated 5 min ago", for the pill above the list.
function updatedLabel(at: number, isAr: boolean): string {
  const min = Math.floor((Date.now() - at) / 60_000);
  if (min < 1) return isAr ? 'تم التحديث الآن' : 'Updated just now';
  return isAr ? `تم التحديث منذ ${min} د` : `Updated ${min} min ago`;
} // matches pulled per direction per "load more"

// The match ids an inline ad unit renders after, given its 1-based slot `n` and
// optional repeat `r`, counted from `startId` (the match the feed lands on, which
// counts as 1) downward. Counting from the top of the day put the ad above the
// screen once the feed began landing on the nearest match further down. Shared by
// the banner card and the square rail so the two placements behave identically.
// Falls back to the last match when there are fewer than `n` from the start.
function feedSlotIds(dateGroups: DateGroup[], startId: string | null, n: number, r: number): Set<string> {
  const ids = new Set<string>();
  if (!startId) return ids;
  let count = 0;
  let started = false;
  let lastId: string | null = null;
  for (const dg of dateGroups) {
    for (const m of dg.matches) {
      if (!started && m.id !== startId) continue;   // skip matches above the start
      started = true;
      lastId = m.id;
      count++;
      if (count === n || (r && count > n && (count - n) % r === 0)) ids.add(m.id);
    }
  }
  if (ids.size === 0 && lastId) ids.add(lastId);  // fewer than N: still show once
  return ids;
}

export default function MatchesFeed({ locale, favouritesOnly = false }: { locale: string; favouritesOnly?: boolean }) {
  const isAr = locale === 'ar';
  const { config } = useApp();

  // Followed competitions/teams (client-only; stored in localStorage). Read on
  // mount and whenever the Favourites tab is activated so a star toggled on
  // another page is reflected when the user returns. The feed itself is not
  // re-fetched — the same loaded matches are just filtered to the favourites.
  const [favComps, setFavComps] = useState<Set<string>>(new Set());
  const [favTeams, setFavTeams] = useState<Set<string>>(new Set());
  useEffect(() => {
    setFavComps(new Set(followedCompetitions()));
    setFavTeams(new Set(followedTeams()));
  }, [favouritesOnly]);
  const hasFavourites = favComps.size > 0 || favTeams.size > 0;

  // Feed-eligible ads, split by creative shape: banner (2:1 full-width card) vs
  // square (1:1 tiles grouped into one horizontal rail). Computed once per config.
  const { feedAd, feedSquareAds } = useMemo(() => {
    const ads = config?.ads ?? [];
    const now = new Date();
    const pool = ads.filter(a => {
      const p = a.placement ?? 'interstitial';
      return adIsLive(a, now) && (p === 'feed' || p === 'both');
    });
    const w = (a: AdItem) => Math.max(1, a.weight ?? 1);

    // Square ads all show together, ordered highest-weight first (tiebreak: id).
    const squares = pool
      .filter(a => a.format === 'square')
      .sort((a, b) => w(b) - w(a) || a.id - b.id);

    // One banner card, picked by weighted random from the banner-format ads.
    const banners = pool.filter(a => a.format !== 'square');
    let banner: AdItem | null = null;
    if (banners.length) {
      let r = Math.random() * banners.reduce((s, a) => s + w(a), 0);
      banner = banners.find(a => (r -= w(a)) < 0) ?? banners[banners.length - 1];
    }
    return { feedAd: banner, feedSquareAds: squares };
  }, [config]);

  const [today, setToday] = useState<string | null>(null);
  // When the matches were last fetched, for the "updated N min ago" pill.
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);
  const [, setClock] = useState(0);  // re-render the pill's relative time
  useEffect(() => {
    const id = setInterval(() => setClock(n => n + 1), 30_000);
    return () => clearInterval(id);
  }, []);
  useEffect(() => { setToday(todayStr()); }, []);

  // Ascending window straddling the nearest date to today: older above, newer below.
  const [past, setPast]       = useState<HomeMatch[]>([]);   // strictly before today, desc from server
  const [future, setFuture]   = useState<HomeMatch[]>([]);   // today and later, asc from server
  const [loading, setLoading] = useState(true);
  const [error, setError]     = useState(false);
  const [pastLimit, setPastLimit]     = useState(STEP);
  const [futureLimit, setFutureLimit] = useState(STEP);
  // Bumped by Retry to force a re-fetch even when the limits are unchanged
  // (React bails out of a same-value state set, so the fetch effect wouldn't
  // otherwise re-run after an error).
  const [reloadNonce, setReloadNonce] = useState(0);

  useEffect(() => {
    if (!today) return;
    let alive = true;
    setLoading(true); setError(false);
    Promise.all([
      fetchAllMatches({ from: today, order: 'asc', limit: futureLimit }),                 // today + upcoming
      fetchAllMatches({ to: shiftDay(today, -1), order: 'desc', limit: pastLimit }),       // older
    ])
      .then(([f, p]) => { if (alive) { setFuture(f); setPast(p); setUpdatedAt(Date.now()); } })
      .catch(() => { if (alive) setError(true); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [today, pastLimit, futureLimit, reloadNonce]);

  // Live auto-refresh: while a today fixture is unfinished, quietly re-fetch
  // every 45s (no spinner, no scroll jump) so scores stay current without a
  // manual reload; also refresh whenever the tab regains focus.
  const hasLiveToday = useMemo(
    () => !!today && future.some(m => m.date === today && m.status.toLowerCase() !== 'completed'),
    [future, today],
  );
  // The latest quiet refetch, kept for pull-to-refresh and the "updated" pill.
  const refetchRef = useRef<(() => Promise<void>) | null>(null);
  useEffect(() => {
    if (!today) return;
    const refetch = () => Promise.all([
      fetchAllMatches({ from: today, order: 'asc', limit: futureLimit }),
      fetchAllMatches({ to: shiftDay(today, -1), order: 'desc', limit: pastLimit }),
    ]).then(([f, p]) => { setFuture(f); setPast(p); setUpdatedAt(Date.now()); }).catch(() => {});
    refetchRef.current = refetch;
    const onVisible = () => { if (document.visibilityState === 'visible') refetch(); };
    document.addEventListener('visibilitychange', onVisible);
    const id = hasLiveToday ? setInterval(refetch, 45000) : undefined;
    return () => {
      document.removeEventListener('visibilitychange', onVisible);
      if (id) clearInterval(id);
    };
  }, [today, futureLimit, pastLimit, hasLiveToday]);

  // Ascending: oldest → nearest(today) → newest.
  const ascending = useMemo(() => [...past].reverse().concat(future), [past, future]);
  // On the Favourites tab, keep only matches of a followed competition or team
  // (home or away). The "All" tab shows everything, as before.
  const visible = useMemo(() => {
    if (!favouritesOnly) return ascending;
    return ascending.filter(m =>
      favComps.has(String(m.competition.id))
      || (!!m.homeTeam && favTeams.has(m.homeTeam.id))
      || (!!m.awayTeam && favTeams.has(m.awayTeam.id)));
  }, [ascending, favouritesOnly, favComps, favTeams]);
  const dateGroups = useMemo(() => groupByDateSortedByTime(visible), [visible]);

  // The date to land on: today/nearest-upcoming if any, otherwise nearest past.
  // Still used for the date-header highlight.
  const anchorDate = future.length ? future[0].date : (past.length ? past[0].date : null);

  // The single match to land on: one that's live right now, else the next about
  // to kick off, else (everything played) the most recent. Scrolling to this —
  // rather than the day header — puts the match nearest in time on screen, not
  // just the top of today. Display order is oldest→newest, each day by kickoff,
  // so the first match at/after now is the next one up.
  const anchorMatchId = useMemo<string | null>(() => {
    const ordered = dateGroups.flatMap(dg => dg.matches);
    if (ordered.length === 0) return null;
    const now = Date.now();
    const live = ordered.find(m => m.status.toLowerCase() === 'live');
    if (live) return live.id;
    const next = ordered.find(m => kickoffTs(m) >= now);
    return (next ?? ordered[ordered.length - 1]).id;
  }, [dateGroups]);

  // The match ad slots count from: the landing match, frozen once the feed has
  // landed so a later refresh (a match ending moves the landing match on) doesn't
  // move the ads under the reader. Reset on a tab switch, where the feed re-lands.
  const [slotStartId, setSlotStartId] = useState<string | null>(null);
  useEffect(() => { setSlotStartId(null); }, [favouritesOnly]);
  useEffect(() => {
    if (slotStartId == null && !loading && anchorMatchId != null) setSlotStartId(anchorMatchId);
  }, [slotStartId, loading, anchorMatchId]);
  const slotStart = useMemo(() => {
    if (slotStartId && dateGroups.some(dg => dg.matches.some(m => m.id === slotStartId))) return slotStartId;
    return anchorMatchId;
  }, [slotStartId, anchorMatchId, dateGroups]);

  // Slots the sponsored card/rail render after, counted from the landing match
  // downward so they sit in the natural forward-scroll path. The
  // banner uses the picked ad's own position/repeat; the square rail uses its
  // lead (highest-weight) tile's, so the whole rail places as one unit.
  const adAfterMatchIds = useMemo<Set<string>>(() => {
    if (!feedAd) return new Set<string>();
    return feedSlotIds(dateGroups, slotStart,
      Math.max(1, feedAd.feed_position ?? 3),
      feedAd.feed_repeat && feedAd.feed_repeat > 0 ? feedAd.feed_repeat : 0);
  }, [feedAd, slotStart, dateGroups]);

  const railAfterMatchIds = useMemo<Set<string>>(() => {
    const lead = feedSquareAds[0];
    if (!lead) return new Set<string>();
    return feedSlotIds(dateGroups, slotStart,
      Math.max(1, lead.feed_position ?? 3),
      lead.feed_repeat && lead.feed_repeat > 0 ? lead.feed_repeat : 0);
  }, [feedSquareAds, slotStart, dateGroups]);

  const anchorRef = useRef<HTMLDivElement | null>(null);

  // "Back to today": while the anchor match (the one the feed lands on) is off
  // screen, a button jumps back to it. `todayDir` says which way it lies, for
  // the arrow; 0 = on screen (or no anchor), so the button hides.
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
  }, [anchorMatchId, loading, favouritesOnly]);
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

  // Floating date chip: once a day's big header has scrolled up under the pinned
  // tab bar, the chip in the upper corner names the day being scrolled through.
  // `pinRef` is a zero-height sticky line just below the tab bar; its top is the
  // line a header must pass. Being sticky inside the feed, it leaves with the
  // feed, so the chip never floats over the news below.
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

  // Land on the nearest match in time after the first load — and again whenever
  // the All / Favourites tab switches (each tab has its own nearest match) — and
  // keep it pinned for a brief settle window, like the tla3bny feed: content
  // above the feed renders late (news, images, ad strips, the CTA bars), each
  // shift nudging the anchor, so a single scroll would leave the view parked on
  // older matches. Stop the instant the user takes over (wheel / touch / key),
  // and never re-centre on later refreshes or when loading older/newer matches.
  // `scroll-mt` on the anchor keeps it clear of the pinned controls + CTA bars.
  const scrollLocked = useRef(false);
  useEffect(() => { scrollLocked.current = false; }, [favouritesOnly]);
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
  }, [loading, anchorMatchId, favouritesOnly]);

  // Prepending older matches shifts everything down; keep the viewport steady.
  const pendingOlder = useRef<number | null>(null);
  useLayoutEffect(() => {
    if (pendingOlder.current == null) return;
    const delta = document.body.scrollHeight - pendingOlder.current;
    window.scrollBy(0, delta);
    pendingOlder.current = null;
  }, [past]);

  const loadOlder = () => { pendingOlder.current = document.body.scrollHeight; setPastLimit(l => l + STEP); };
  const loadNewer = () => setFutureLimit(l => l + STEP);

  const hasMoreOlder = past.length >= pastLimit;
  const hasMoreNewer = future.length >= futureLimit;

  // Favourites tab with nothing followed yet: a prompt instead of an empty feed.
  // Shown immediately (no need to wait on the fetch).
  if (favouritesOnly && !hasFavourites) {
    return (
      <div className="bg-cardBg border border-bdr rounded-2xl p-8 text-center">
        <div className="text-4xl mb-3">⭐</div>
        <p className="text-text font-bold text-sm mb-1">
          {isAr ? 'لا توجد مفضلة بعد' : 'No favourites yet'}
        </p>
        <p className="text-hint text-xs leading-relaxed">
          {isAr
            ? 'لم تختر أي فريق أو بطولة في المفضلة بعد. اضغط على النجمة ⭐ في صفحة أي فريق أو بطولة لإضافته هنا.'
            : 'No favourite team or competition selected yet. Tap the ⭐ on any team or competition to add it here.'}
        </p>
      </div>
    );
  }
  if (loading && ascending.length === 0) {
    return (
      <div className="bg-cardBg border border-bdr rounded-2xl p-6 text-center">
        <div className="w-6 h-6 border-2 border-bdr border-t-aqua rounded-full animate-spin mx-auto mb-2" />
        <p className="text-hint text-sm">{isAr ? 'جاري تحميل المباريات...' : 'Loading matches...'}</p>
      </div>
    );
  }
  if (error) {
    return (
      <div className="bg-cardBg border border-bdr rounded-2xl p-6 text-center space-y-3">
        <p className="text-red-400 text-sm">{isAr ? 'تعذر تحميل المباريات' : 'Could not load matches'}</p>
        <button onClick={() => setReloadNonce(n => n + 1)} className="bg-aqua text-on-accent font-bold px-6 py-2 rounded-xl text-sm">
          {isAr ? 'إعادة المحاولة' : 'Retry'}
        </button>
      </div>
    );
  }
  if (dateGroups.length === 0) {
    // On the Favourites tab the user's matches may just be outside the loaded
    // date window, so keep the load-more buttons available to widen it.
    return (
      <div className="bg-cardBg border border-bdr rounded-2xl p-6 text-center space-y-3">
        <p className="text-teal text-sm">
          {favouritesOnly
            ? (isAr ? 'لا توجد مباريات لمتابعاتك في هذه الفترة' : 'No matches for your favourites in this range')
            : (isAr ? 'لا توجد مباريات' : 'No matches')}
        </p>
        {favouritesOnly && (hasMoreOlder || hasMoreNewer) && (
          <div className="flex gap-2 justify-center">
            {hasMoreOlder && (
              <button onClick={loadOlder} disabled={loading}
                className="bg-cardBg border border-aqua/30 text-aqua font-bold text-xs py-2 px-4 rounded-xl active:bg-aqua/10 disabled:opacity-50">
                {isAr ? '↑ مباريات أقدم' : '↑ Older'}
              </button>
            )}
            {hasMoreNewer && (
              <button onClick={loadNewer} disabled={loading}
                className="bg-cardBg border border-aqua/30 text-aqua font-bold text-xs py-2 px-4 rounded-xl active:bg-aqua/10 disabled:opacity-50">
                {isAr ? '↓ مباريات أحدث' : '↓ Newer'}
              </button>
            )}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-5">
      {/* 3.5rem = the pinned All/Favourites bar under the site header. */}
      {/* h-8 reserves a strip for the two pills at the top of the feed, so at
          rest they don't sit on the first row; once stuck it is see-through. */}
      <div ref={pinRef}
        className="sticky top-[calc(var(--header-h,0px)_+_3.5rem)] z-20 h-8 pointer-events-none">
        {/* When the list was last updated; tapping it refreshes. */}
        {updatedAt != null && (
          <button onClick={refreshNow} disabled={refreshing}
            className="pointer-events-auto absolute start-0 top-1.5 bg-cardBg/95 backdrop-blur border border-bdr text-hint text-[10px] px-2.5 py-1 rounded-full shadow-md active:bg-aqua/10">
            <span className={`inline-block me-1 ${refreshing ? 'animate-spin' : ''}`}>⟳</span>
            {refreshing ? (isAr ? 'جاري التحديث' : 'Updating') : updatedLabel(updatedAt, isAr)}
          </button>
        )}
        <span aria-hidden={!floatDate} className={`absolute end-0 top-1.5 bg-cardBg/95 backdrop-blur border border-aqua/40 text-aqua text-xs font-bold px-3 py-1 rounded-full shadow-md transition-opacity duration-150 ${
          floatDate ? 'opacity-100' : 'opacity-0 pointer-events-none'}`}>
          {floatDate ? formatMatchDate(floatDate, locale) : ''}
        </span>
      </div>

      {/* Pull-to-refresh indicator, under the site header. */}
      {(pull > 0 || refreshing) && (
        <div className="fixed top-[calc(var(--header-h,0px)_+_0.5rem)] inset-x-0 z-40 flex justify-center pointer-events-none"
          style={{ transform: `translateY(${refreshing ? 0 : pull - 40}px)` }}>
          <span className="bg-cardBg border border-aqua/40 text-aqua text-xs font-bold px-3 py-1.5 rounded-full shadow-md">
            <span className={`inline-block me-1 ${refreshing ? 'animate-spin' : ''}`}
              style={refreshing ? undefined : { transform: `rotate(${pull * 3}deg)` }}>⟳</span>
            {refreshing
              ? (isAr ? 'جاري التحديث' : 'Updating')
              : pull >= PULL_TRIGGER ? (isAr ? 'اترك للتحديث' : 'Release to refresh') : (isAr ? 'اسحب للتحديث' : 'Pull to refresh')}
          </span>
        </div>
      )}

      {/* Back to today: a pill above the bottom nav while the landing match is off screen. */}
      {todayDir !== 0 && (
        <div className="fixed bottom-24 inset-x-0 z-40 flex justify-center pointer-events-none">
          <button onClick={backToToday}
            className="pointer-events-auto bg-aqua text-on-accent font-bold text-xs px-4 py-2 rounded-full shadow-lg active:opacity-80">
            {todayDir < 0 ? '↑' : '↓'} {isAr ? 'العودة لليوم' : 'Back to today'}
          </button>
        </div>
      )}

      {hasMoreOlder && (
        <button onClick={loadOlder} disabled={loading}
          className="w-full bg-cardBg border border-aqua/30 text-aqua font-bold text-sm py-3 rounded-xl active:bg-aqua/10 disabled:opacity-50">
          {loading ? (isAr ? 'جاري التحميل...' : 'Loading...') : (isAr ? '↑ مباريات أقدم' : '↑ Older matches')}
        </button>
      )}

      {dateGroups.map(dg => {
        const isAnchor = dg.date === anchorDate;
        const isToday = today != null && dg.date === today;
        return (
          <Fragment key={dg.date}>
          <div className="space-y-2 scroll-mt-[calc(var(--header-h,9rem)_+_3.5rem)]">
            {/* Big day divider: the day's name with its match count below. */}
            <div
              ref={el => { if (el) dayHeaderEls.current.set(dg.date, el); else dayHeaderEls.current.delete(dg.date); }}
              className="bg-cardBg/60 border border-bdr rounded-2xl py-6 px-4 text-center">
              <h3 className={`flex items-center justify-center gap-3 font-extrabold text-2xl ${isToday || isAnchor ? 'text-aqua' : 'text-text'}`}>
                <span className="text-hint font-normal">—</span>
                {formatMatchDate(dg.date, locale)}
                <span className="text-hint font-normal">—</span>
              </h3>
              <p className="text-hint text-xs mt-1.5">{matchCountLabel(dg.matches.length, locale)}</p>
            </div>

            {/* Flat per-day list ordered by kickoff time. Each card carries its own
                competition label (tap → that competition) and group header, re-shown
                only when it differs from the preceding match so a run of the same
                competition isn't repeated needlessly. */}
            {dg.matches.map((m, i) => {
              const prev = i > 0 ? dg.matches[i - 1] : null;
              const compChanged  = !prev || prev.competition.id !== m.competition.id;
              // The header names the stage too when the competition has several
              // (each restarts its groups), e.g. «سوبر القاهرة · المجموعة الرابعة».
              const stage = m.stageName ? localize(m.stageName, locale) : '';
              const header = [stage, m.group ? groupLabel(m.group, locale) : ''].filter(Boolean).join(' · ');
              const prevStage = prev?.stageName ? localize(prev.stageName, locale) : '';
              const groupChanged = compChanged || (prev!.group || '') !== (m.group || '') || prevStage !== stage;
              return (
                <Fragment key={m.id}>
                  {/* Scroll anchor sits just above this match (and its headers)
                      so the first paint lands on the nearest match in time. */}
                  {/* +2.5rem keeps the landing match clear of the pills strip. */}
                  {m.id === anchorMatchId && <div ref={anchorRef} aria-hidden
                    className="scroll-mt-[calc(var(--header-h,9rem)_+_6rem)]" />}
                  {compChanged && (
                    <EntityLink entity="competition" id={m.competition.id}
                      className="w-full flex items-center gap-2 bg-cardBg border border-aqua/30 rounded-xl px-3 py-2.5 text-start active:bg-aqua/10 transition-colors">
                      <span className="text-base">🏆</span>
                      <span className="flex-1 text-aqua font-bold text-xs leading-tight">{localize(m.competition.title, locale)}</span>
                      <span className="text-aqua text-sm">{isAr ? '‹' : '›'}</span>
                    </EntityLink>
                  )}
                  {groupChanged && header && (
                    <div className="flex items-center gap-2 px-0.5">
                      <span className="text-teal text-[11px] font-bold">{header}</span>
                      <span className="flex-1 h-px bg-bdr/60" />
                    </div>
                  )}
                  <MatchCard match={toMatch(m)} homeTeam={toTeam(m.homeTeam)} awayTeam={toTeam(m.awayTeam)} locale={locale} showGroup={false} />
                  {feedAd && adAfterMatchIds.has(m.id) && <FeedAdCard ad={feedAd} />}
                  {railAfterMatchIds.has(m.id) && <FeedAdRail ads={feedSquareAds} />}
                </Fragment>
              );
            })}
          </div>
          </Fragment>
        );
      })}

      {hasMoreNewer && (
        <button onClick={loadNewer} disabled={loading}
          className="w-full bg-cardBg border border-aqua/30 text-aqua font-bold text-sm py-3 rounded-xl active:bg-aqua/10 disabled:opacity-50">
          {loading ? (isAr ? 'جاري التحميل...' : 'Loading...') : (isAr ? '↓ مباريات أحدث' : '↓ Newer matches')}
        </button>
      )}
    </div>
  );
}
