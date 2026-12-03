'use client';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useApp } from '@/context/AppContext';
import { fetchVenue } from '@/lib/api';
import EntityLink from '@/components/ui/EntityLink';
import { useDocumentMeta } from '@/lib/useDocumentMeta';
import { localize, formatMatchDate, safeUrl, todayStr } from '@/lib/utils';
import MatchCard from '@/components/competition/MatchCard';
import { toMatch, toTeam } from '@/lib/homeMatch';
import type { HomeMatch, VenuePublic } from '@/lib/types';

const Spinner = () => (
  <div className="min-h-[70vh] grid place-items-center">
    <div className="w-7 h-7 border-2 border-bdr border-t-aqua rounded-full animate-spin" />
  </div>
);

// The filters live on the CURRENT path's query so a view is shareable.
function venueHref(search: string): string {
  const base = typeof window !== 'undefined' ? window.location.pathname : '/venue';
  return search ? `${base}?${search}` : base;
}

const dayNum = (d: string) => Math.round(Date.parse(`${d}T00:00:00Z`) / 86_400_000);

/** The match date closest to today (a future date wins a tie), or null. */
function nearestDate(dates: string[], today: string): string | null {
  const t = dayNum(today);
  let best: string | null = null;
  let bestGap = Infinity;
  for (const d of dates) {
    if (!d) continue;
    const diff = dayNum(d) - t;
    const gap = Math.abs(diff) - (diff >= 0 ? 0.5 : 0);  // prefer upcoming on a tie
    if (gap < bestGap) { bestGap = gap; best = d; }
  }
  return best;
}

/** "اليوم" / "غداً" / weekday + date — with the year when it isn't this year,
 *  since a venue's history spans seasons. */
function dayLabel(d: string, today: string, locale: string): string {
  if (d.slice(0, 4) === today.slice(0, 4)) return formatMatchDate(d, locale);
  const [y, mo, dd] = d.split('-').map(Number);
  return new Date(y, (mo || 1) - 1, dd || 1).toLocaleDateString(
    locale === 'ar' ? 'ar-EG' : 'en-US', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
}

function Stat({ v, label, color = 'text-text' }: { v: string | number; label: string; color?: string }) {
  return (
    <div className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-xl py-2 px-1 text-center">
      <p className={`font-extrabold text-lg leading-tight tnum ${color}`}>{v}</p>
      <p className="text-hint text-[10px] mt-0.5">{label}</p>
    </div>
  );
}

// Venue page keyed by an explicit id. Its job: "how many matches are played here
// on a given day, and who plays here today". So matches are one flat list grouped
// by date (oldest → newest), every day collapsed to a header with its match count
// except the day nearest today, which is expanded and scrolled into view.
export default function VenueView({ id }: { id: string }) {
  const { locale } = useApp();
  const router = useRouter();
  const params = useSearchParams();
  const isAr = locale === 'ar';
  const [v, setV] = useState<VenuePublic | null>(null);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [copied, setCopied] = useState(false);
  const dayRefs = useRef(new Map<string, HTMLDivElement>());
  // The venue header (name, map button, numbers) stays pinned while the match
  // list scrolls under it; its live height offsets each day's scroll target.
  const pinnedRef = useRef<HTMLDivElement>(null);
  const [pinnedH, setPinnedH] = useState(0);

  useEffect(() => {
    if (!id) { setLoading(false); return; }
    setLoading(true);
    fetchVenue(id).then(setV).finally(() => setLoading(false));
  }, [id]);

  const setParam = (k: string, val: string | null) => {
    const q = new URLSearchParams(params.toString());
    if (val) q.set(k, val); else q.delete(k);
    if (k === 'season') q.delete('comp');  // a competition belongs to one season
    router.replace(venueHref(q.toString()), { scroll: false });
  };
  const season = params.get('season') ?? '';
  const comp = params.get('comp') ?? '';

  const seasons = useMemo(() => {
    const seen = new Map<number, string>();
    for (const c of v?.competitions ?? []) {
      if (c.season && !seen.has(c.season.id)) seen.set(c.season.id, localize(c.season.name ?? '', locale));
    }
    return [...seen.entries()].sort((a, b) => b[0] - a[0]);
  }, [v, locale]);
  const comps = useMemo(
    () => (v?.competitions ?? []).filter(c => !season || String(c.season?.id ?? '') === season),
    [v, season]);
  const compIds = useMemo(() => new Set(comps.map(c => c.id)), [comps]);

  // One group per day, oldest first, each day by kickoff time; undated last.
  const days = useMemo(() => {
    const list = (v?.matches ?? []).filter(m =>
      (!comp || String(m.competition.id) === comp) && (!season || compIds.has(m.competition.id)));
    const byDate = new Map<string, HomeMatch[]>();
    for (const m of list) (byDate.get(m.date) ?? byDate.set(m.date, []).get(m.date)!).push(m);
    return [...byDate.entries()]
      .sort(([a], [b]) => (!a ? 1 : !b ? -1 : a.localeCompare(b)))
      .map(([date, items]) => ({
        date,
        items: items.sort((x, y) => (x.time || '99').localeCompare(y.time || '99')),
      }));
  }, [v, comp, season, compIds]);

  const today = todayStr();
  const focus = useMemo(() => nearestDate(days.map(d => d.date), today), [days, today]);

  useEffect(() => {
    const el = pinnedRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setPinnedH(el.offsetHeight));
    ro.observe(el);
    setPinnedH(el.offsetHeight);
    return () => ro.disconnect();
  }, [v, loading]);

  // Expand + scroll to the nearest day whenever the list (or a filter) changes.
  useEffect(() => {
    if (!focus || loading) return;  // the list must be on the page to scroll to it
    setOpen(new Set([focus]));
    const t = setTimeout(() => {
      dayRefs.current.get(focus)?.scrollIntoView({ block: 'start', behavior: 'smooth' });
    }, 50);
    return () => clearTimeout(t);
  }, [focus, loading]);

  const name = v ? localize(v.name, locale) : '';
  useDocumentMeta(name, v ? (isAr ? `${v.stats.matches} مباراة على هذا الملعب` : `${v.stats.matches} matches at this venue`) : '');

  if (loading) return <Spinner />;
  if (!v) return <div className="p-8 text-center text-hint">{isAr ? 'الملعب غير موجود' : 'Venue not found'}</div>;

  const mapUrl = safeUrl(v.url);
  const bookUrl = safeUrl(v.whatsapp_url);
  const share = async () => {
    const url = window.location.href.split('?')[0];
    try {
      if (navigator.share) { await navigator.share({ title: name, url }); return; }
      await navigator.clipboard.writeText(url);
      setCopied(true); setTimeout(() => setCopied(false), 2000);
    } catch { /* dismissed */ }
  };
  const toggle = (d: string) => setOpen(o => {
    const n = new Set(o); if (n.has(d)) n.delete(d); else n.add(d); return n;
  });
  const countLabel = (n: number) => (isAr ? `${n} مباراة` : `${n} ${n === 1 ? 'match' : 'matches'}`);

  const s = v.stats;
  return (
    <div className="min-h-screen bg-darkBg pb-24">
      {/* Pinned: venue header (back · name · share) + map button + numbers. */}
      <div ref={pinnedRef} className="sticky top-[var(--header-h,0px)] z-30 bg-darkBg border-b border-bdr shadow-[0_10px_24px_-18px_rgba(0,0,0,0.8)]">
        {/* Hero — kept compact since it stays on screen. */}
        <div className="relative overflow-hidden bg-gradient-to-b from-cardBg to-cardBg2 border-b border-bdr px-4 py-3">
          <div className="absolute -left-10 -top-10 w-44 h-44 rounded-full bg-[radial-gradient(circle,rgb(var(--accent-rgb)/0.16),transparent_65%)]" />
          <div className="relative flex items-center gap-3">
            <button onClick={() => router.back()} className="text-aqua text-2xl font-bold leading-none" aria-label={isAr ? 'رجوع' : 'Back'}>‹</button>
            <div className="w-14 h-14 rounded-2xl grid place-items-center text-3xl bg-aqua/10 border border-aqua/20 flex-shrink-0">🏟️</div>
            <div className="min-w-0 flex-1">
              <h1 className="text-lg font-extrabold leading-tight">{name}</h1>
              <div className="flex flex-wrap gap-1.5 mt-1.5">
                {s.competitions > 0 && <span className="text-[11px] text-teal bg-cardBg2 border border-bdr rounded-full px-2.5 py-0.5 tnum">{isAr ? `${s.competitions} بطولة` : `${s.competitions} competitions`}</span>}
                {s.teams > 0 && <span className="text-[11px] text-teal bg-cardBg2 border border-bdr rounded-full px-2.5 py-0.5 tnum">{isAr ? `${s.teams} فريق` : `${s.teams} teams`}</span>}
              </div>
            </div>
            <button onClick={share} className="self-start text-aqua text-xs font-bold border border-aqua/30 rounded-lg px-2.5 py-1 flex-shrink-0">
              {copied ? (isAr ? '✓ تم النسخ' : '✓ Copied') : (isAr ? '↗ مشاركة' : '↗ Share')}
            </button>
          </div>
          {(mapUrl || bookUrl) && (
            <div className="relative mt-3 flex gap-2">
              {mapUrl && (
                <a href={mapUrl} target="_blank" rel="noopener noreferrer"
                  className="flex-1 min-w-0 flex items-center justify-center gap-2 text-on-accent font-extrabold text-sm bg-aqua rounded-xl py-2 hover:opacity-90 transition-opacity">
                  📍 {isAr ? 'فتح في الخرائط' : 'Open in Maps'}
                </a>
              )}
              {/* The message is prefilled by the server and tells the manager the
                  booking came through youthscores. */}
              {bookUrl && (
                <a href={bookUrl} target="_blank" rel="noopener noreferrer"
                  className="flex-1 min-w-0 flex flex-col items-center justify-center text-white font-extrabold text-sm bg-[#25D366] rounded-xl py-1.5 hover:opacity-90 transition-opacity">
                  <span>💬 {isAr ? 'احجز الملعب' : 'Book this venue'}</span>
                  {v.manager_name && <span className="text-[10px] font-bold opacity-90 truncate max-w-full px-2">{v.manager_name}</span>}
                </a>
              )}
            </div>
          )}
        </div>

        {/* Numbers */}
        <div className="px-4 py-2.5 grid grid-cols-4 gap-2">
          <Stat v={s.matches} label={isAr ? 'مباراة' : 'Matches'} />
          <Stat v={s.played} label={isAr ? 'لُعبت' : 'Played'} color="text-aqua" />
          <Stat v={s.goals} label={isAr ? 'هدف' : 'Goals'} color="text-gold" />
          <Stat v={s.avg_goals ?? '—'} label={isAr ? 'هدف/مباراة' : 'Goals/match'} color="text-gold" />
        </div>
      </div>

      {/* Matches by date */}
      <div className="px-4 pt-5">
        <h2 className="text-text font-bold text-sm mb-2">{isAr ? 'المباريات حسب اليوم' : 'Matches by day'}</h2>

        {(seasons.length > 1 || v.competitions.length > 1) && (
          <div className="grid grid-cols-2 gap-2 mb-3">
            <select value={season} onChange={e => setParam('season', e.target.value || null)}
              className="bg-cardBg border border-bdr rounded-xl px-3 py-2 text-text text-xs outline-none focus:border-aqua">
              <option value="">{isAr ? 'كل المواسم' : 'All seasons'}</option>
              {seasons.map(([sid, sname]) => <option key={sid} value={sid}>{sname}</option>)}
            </select>
            <select value={comp} onChange={e => setParam('comp', e.target.value || null)}
              className="bg-cardBg border border-bdr rounded-xl px-3 py-2 text-text text-xs outline-none focus:border-aqua">
              <option value="">{isAr ? 'كل البطولات' : 'All competitions'}</option>
              {comps.map(c => <option key={c.id} value={c.id}>{localize(c.title, locale)} ({c.matches})</option>)}
            </select>
          </div>
        )}

        {days.length === 0 && (
          <p className="text-hint text-sm text-center py-10">{isAr ? 'لا توجد مباريات على هذا الملعب' : 'No matches at this venue'}</p>
        )}

        <div className="space-y-2">
          {days.map(d => {
            const isOpen = open.has(d.date);
            const isToday = d.date === today;
            const past = !!d.date && d.date < today;
            return (
              <div key={d.date || 'tbd'}
                ref={el => { if (el) dayRefs.current.set(d.date, el); else dayRefs.current.delete(d.date); }}
                style={{ scrollMarginTop: `calc(var(--header-h, 0px) + ${pinnedH + 8}px)` }}>
                <button onClick={() => toggle(d.date)} aria-expanded={isOpen}
                  className={`w-full flex items-center gap-2 rounded-xl border px-3 py-2.5 text-start transition-colors ${
                    isToday ? 'bg-aqua/10 border-aqua/40' : 'bg-cardBg border-bdr hover:border-aqua/30'}`}>
                  <span className={`flex-1 text-sm font-bold ${isToday ? 'text-aqua' : past ? 'text-hint' : 'text-text'}`}>
                    {d.date ? dayLabel(d.date, today, locale) : (isAr ? 'موعد غير محدد' : 'Date TBD')}
                  </span>
                  <span className="text-[11px] text-teal tnum">{countLabel(d.items.length)}</span>
                  <span className={`text-hint text-xs transition-transform ${isOpen ? 'rotate-90' : ''}`}>{isAr ? '‹' : '›'}</span>
                </button>
                {isOpen && (
                  <div className="pt-2">
                    {d.items.map(m => (
                      <div key={m.id}>
                        <EntityLink entity="competition" id={m.competition.id}
                          className="text-hint text-[10px] hover:text-aqua truncate max-w-full w-fit block mb-0.5">
                          🏆 {localize(m.competition.title, locale)}
                        </EntityLink>
                        <MatchCard match={toMatch(m)} homeTeam={toTeam(m.homeTeam)} awayTeam={toTeam(m.awayTeam)}
                          locale={locale} />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
