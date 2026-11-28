'use client';
import { useEffect, useMemo, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useApp } from '@/context/AppContext';
import { fetchVenue } from '@/lib/api';
import { hrefFor } from '@/lib/links';
import { useDocumentMeta } from '@/lib/useDocumentMeta';
import { localize, formatMatchDate, safeUrl, teamNameLines, cloudinaryUrl } from '@/lib/utils';
import TabStrip from '@/components/ui/TabStrip';
import MatchCard from '@/components/competition/MatchCard';
import { toMatch, toTeam } from '@/lib/homeMatch';
import type { HomeMatch, VenuePublic } from '@/lib/types';

const Spinner = () => (
  <div className="min-h-[70vh] grid place-items-center">
    <div className="w-7 h-7 border-2 border-bdr border-t-aqua rounded-full animate-spin" />
  </div>
);

const PAGE = 30;
const TAB_SLUGS = ['upcoming', 'results'] as const;
// Not played yet (or still running): everything except a final result.
const isUpcoming = (m: HomeMatch) => m.status !== 'completed' && m.status !== 'cancelled';

// The tab/filters live on the CURRENT path's query so a view is shareable.
function venueHref(search: string): string {
  const base = typeof window !== 'undefined' ? window.location.pathname : '/venue';
  return search ? `${base}?${search}` : base;
}

function Stat({ v, label, color = 'text-text' }: { v: string | number; label: string; color?: string }) {
  return (
    <div className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-xl py-3 px-1 text-center">
      <p className={`font-extrabold text-xl tnum ${color}`}>{v}</p>
      <p className="text-hint text-[10px] mt-0.5">{label}</p>
    </div>
  );
}

// Venue page keyed by an explicit id: the ground's map link, headline numbers,
// the teams that play there most, and its matches (upcoming / results) with
// season + competition filters.
export default function VenueView({ id }: { id: string }) {
  const { locale } = useApp();
  const router = useRouter();
  const params = useSearchParams();
  const isAr = locale === 'ar';
  const [v, setV] = useState<VenuePublic | null>(null);
  const [loading, setLoading] = useState(true);
  const [shown, setShown] = useState(PAGE);
  const [copied, setCopied] = useState(false);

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
    setShown(PAGE);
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

  const filtered = useMemo(() => (v?.matches ?? []).filter(m =>
    (!comp || String(m.competition.id) === comp) && (!season || compIds.has(m.competition.id))),
  [v, comp, season, compIds]);
  // Upcoming soonest-first; results newest-first (the server sends newest-first).
  const upcoming = useMemo(() => filtered.filter(isUpcoming).reverse(), [filtered]);
  const results = useMemo(() => filtered.filter(m => !isUpcoming(m)), [filtered]);

  const rawTab = (TAB_SLUGS as readonly string[]).indexOf(params.get('tab') ?? '');
  // With no explicit tab, open on upcoming only when there is something coming.
  const tab = rawTab >= 0 ? rawTab : (upcoming.length ? 0 : 1);
  const list = tab === 0 ? upcoming : results;

  const name = v ? localize(v.name, locale) : '';
  useDocumentMeta(name, v ? (isAr ? `${v.stats.matches} مباراة على هذا الملعب` : `${v.stats.matches} matches at this venue`) : '');

  if (loading) return <Spinner />;
  if (!v) return <div className="p-8 text-center text-hint">{isAr ? 'الملعب غير موجود' : 'Venue not found'}</div>;

  const mapUrl = safeUrl(v.url);
  const share = async () => {
    const url = window.location.href.split('?')[0];
    try {
      if (navigator.share) { await navigator.share({ title: name, url }); return; }
      await navigator.clipboard.writeText(url);
      setCopied(true); setTimeout(() => setCopied(false), 2000);
    } catch { /* dismissed */ }
  };

  // One date header per day, cards beneath with the competition named on each.
  const rows: { date: string; items: HomeMatch[] }[] = [];
  for (const m of list.slice(0, shown)) {
    const last = rows[rows.length - 1];
    if (last && last.date === m.date) last.items.push(m); else rows.push({ date: m.date, items: [m] });
  }

  const s = v.stats;
  return (
    <div className="min-h-screen bg-darkBg pb-24">
      <div className="sticky top-[var(--header-h,0px)] z-30 bg-cardBg/90 backdrop-blur border-b border-bdr flex items-center gap-3 px-4 py-3">
        <button onClick={() => router.back()} className="text-aqua text-xl font-bold" aria-label={isAr ? 'رجوع' : 'Back'}>‹</button>
        <span className="flex-1 text-aqua font-bold text-sm truncate">{name}</span>
        <button onClick={share} className="text-aqua text-xs font-bold border border-aqua/30 rounded-lg px-2.5 py-1">
          {copied ? (isAr ? '✓ تم النسخ' : '✓ Copied') : (isAr ? '↗ مشاركة' : '↗ Share')}
        </button>
      </div>

      {/* Hero */}
      <div className="relative overflow-hidden bg-gradient-to-b from-cardBg to-cardBg2 border-b border-bdr p-5">
        <div className="absolute -left-10 -top-10 w-44 h-44 rounded-full bg-[radial-gradient(circle,rgb(var(--accent-rgb)/0.16),transparent_65%)]" />
        <div className="relative flex items-center gap-4">
          <div className="w-20 h-20 rounded-2xl grid place-items-center text-4xl bg-aqua/10 border border-aqua/20 flex-shrink-0">🏟️</div>
          <div className="min-w-0">
            <h1 className="text-xl font-extrabold leading-tight">{name}</h1>
            <div className="flex flex-wrap gap-1.5 mt-2">
              {s.competitions > 0 && <span className="text-[11px] text-teal bg-cardBg2 border border-bdr rounded-full px-2.5 py-0.5 tnum">{isAr ? `${s.competitions} بطولة` : `${s.competitions} competitions`}</span>}
              {s.teams > 0 && <span className="text-[11px] text-teal bg-cardBg2 border border-bdr rounded-full px-2.5 py-0.5 tnum">{isAr ? `${s.teams} فريق` : `${s.teams} teams`}</span>}
            </div>
          </div>
        </div>
        {mapUrl && (
          <a href={mapUrl} target="_blank" rel="noopener noreferrer"
            className="relative mt-4 flex items-center justify-center gap-2 w-full text-on-accent font-extrabold text-sm bg-aqua rounded-xl py-2.5 hover:opacity-90 transition-opacity">
            📍 {isAr ? 'فتح في الخرائط' : 'Open in Maps'}
          </a>
        )}
      </div>

      {/* Numbers */}
      <div className="px-4 pt-4 grid grid-cols-4 gap-2">
        <Stat v={s.matches} label={isAr ? 'مباراة' : 'Matches'} />
        <Stat v={s.played} label={isAr ? 'لُعبت' : 'Played'} color="text-aqua" />
        <Stat v={s.goals} label={isAr ? 'هدف' : 'Goals'} color="text-gold" />
        <Stat v={s.avg_goals ?? '—'} label={isAr ? 'هدف/مباراة' : 'Goals/match'} color="text-gold" />
      </div>

      {/* Teams that play here most */}
      {v.top_teams.length > 0 && (
        <div className="px-4 pt-5">
          <h2 className="text-text font-bold text-sm mb-2">{isAr ? 'الأكثر لعبًا هنا' : 'Plays here most'}</h2>
          <div className="flex gap-2 overflow-x-auto no-scrollbar pb-1">
            {v.top_teams.map(t => {
              const lines = teamNameLines({ name: t.name, clubName: t.clubName }, locale);
              return (
                <button key={t.id} onClick={() => router.push(hrefFor('team', t.id))}
                  className="flex-shrink-0 w-28 bg-cardBg border border-bdr rounded-xl p-2.5 text-center hover:border-aqua/30 transition-colors">
                  {t.logo
                    ? <img src={cloudinaryUrl(t.logo, 80)} alt="" className="w-9 h-9 mx-auto rounded-lg object-contain" />
                    : <span className="w-9 h-9 mx-auto grid place-items-center rounded-lg bg-darkBg text-hint">🛡️</span>}
                  <p className="text-text text-[11px] font-bold mt-1.5 leading-tight line-clamp-2">{lines.primary}</p>
                  <p className="text-hint text-[10px] tnum mt-0.5">{isAr ? `${t.matches} مباراة` : `${t.matches} matches`}</p>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Matches */}
      <div className="pt-5">
        <TabStrip
          tabs={[
            { label: `${isAr ? 'القادمة' : 'Upcoming'} (${upcoming.length})`, icon: '📅' },
            { label: `${isAr ? 'النتائج' : 'Results'} (${results.length})`, icon: '🏁' },
          ]}
          current={tab}
          onChange={i => setParam('tab', TAB_SLUGS[i])}
        />

        {(seasons.length > 1 || v.competitions.length > 1) && (
          <div className="px-4 pt-3 grid grid-cols-2 gap-2">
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

        <div className="px-4 pt-3">
          {list.length === 0 && (
            <p className="text-hint text-sm text-center py-10">
              {tab === 0 ? (isAr ? 'لا توجد مباريات قادمة على هذا الملعب' : 'No upcoming matches here')
                         : (isAr ? 'لا توجد نتائج بعد' : 'No results yet')}
            </p>
          )}
          {rows.map(r => (
            <div key={r.date || 'tbd'} className="mb-3">
              <p className="text-teal text-xs font-bold mb-1.5">
                {r.date ? formatMatchDate(r.date, locale) : (isAr ? 'موعد غير محدد' : 'Date TBD')}
              </p>
              {r.items.map(m => (
                <div key={m.id}>
                  <button onClick={() => router.push(hrefFor('competition', m.competition.id))}
                    className="text-hint text-[10px] hover:text-aqua truncate max-w-full block mb-0.5">
                    🏆 {localize(m.competition.title, locale)}
                  </button>
                  <MatchCard match={toMatch(m)} homeTeam={toTeam(m.homeTeam)} awayTeam={toTeam(m.awayTeam)}
                    locale={locale} onClick={() => router.push(hrefFor('match', m.id))} />
                </div>
              ))}
            </div>
          ))}
          {list.length > shown && (
            <button onClick={() => setShown(n => n + PAGE)}
              className="w-full text-sm font-bold py-2.5 rounded-xl border border-bdr text-teal bg-cardBg">
              {isAr ? `عرض المزيد (${list.length - shown})` : `Show more (${list.length - shown})`}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
