'use client';
import { useEffect, useState } from 'react';
import { useSearchParams, useRouter } from 'next/navigation';
import { useApp } from '@/context/AppContext';
import { fetchPlayer } from '@/lib/api';
import EntityLink from '@/components/ui/EntityLink';
import { useDocumentMeta } from '@/lib/useDocumentMeta';
import { localize, cloudinaryUrl } from '@/lib/utils';
import TabStrip from '@/components/ui/TabStrip';
import type { PlayerFull, PlayerMatch, PlayerSeasonStats } from '@/lib/types';

const Spinner = () => (
  <div className="min-h-[70vh] grid place-items-center">
    <div className="w-7 h-7 border-2 border-bdr border-t-aqua rounded-full animate-spin" />
  </div>
);

// The player's tab (?tab=season|career|matches) is written onto the CURRENT path
// so it works on both the legacy /player?id= form and the /player/5/ path route.
function playerHref(search: string): string {
  const base = typeof window !== 'undefined' ? window.location.pathname : '/player';
  return search ? `${base}?${search}` : base;
}

// One stat cell (big summary grids).
function StatCard({ v, label, color }: { v: number; label: string; color: string }) {
  return (
    <div className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-xl py-3 px-1 text-center">
      <p className={`font-extrabold text-xl tnum ${color}`}>{v}</p>
      <p className="text-hint text-[10px] mt-0.5">{label}</p>
    </div>
  );
}

// The stats the user asked for: participation, goals, assists, yellow, red — plus
// clean sheets (passed via `cs`) for goalkeepers.
function StatGrid({ s, cs, isAr }: { s: { appearances: number; goals: number; assists: number; yellow_cards: number; red_cards: number }; cs?: number; isAr: boolean }) {
  const cells = [
    { v: s.appearances,  l: isAr ? 'مباراة' : 'Apps',    c: 'text-text' },
    { v: s.goals,        l: isAr ? 'هدف'    : 'Goals',   c: 'text-gold' },
    { v: s.assists,      l: isAr ? 'صناعة'  : 'Assists', c: 'text-aqua' },
    { v: s.yellow_cards, l: isAr ? 'صفراء'  : 'Yellow',  c: 'text-yellow-400' },
    { v: s.red_cards,    l: isAr ? 'حمراء'  : 'Red',     c: 'text-red-500' },
  ];
  if (cs !== undefined) cells.push({ v: cs, l: isAr ? 'نظيفة' : 'Clean', c: 'text-green-400' });
  return <div className={`grid ${cells.length === 6 ? 'grid-cols-6' : 'grid-cols-5'} gap-2`}>{cells.map(k => <StatCard key={k.l} v={k.v} label={k.l} color={k.c} />)}</div>;
}

// Compact non-zero contribution chips for list rows (competitions, matches).
// `clean` shows a 🧤 count (goalkeeper clean sheets).
function Contrib({ goals, assists, yellow, red, clean }: { goals: number; assists: number; yellow: number; red: number; clean?: number }) {
  const chips: React.ReactNode[] = [];
  if (clean && clean > 0) chips.push(<span key="cs" className="text-green-400 font-bold tnum">🧤 {clean}</span>);
  if (goals > 0)   chips.push(<span key="g" className="text-gold font-bold tnum">⚽ {goals}</span>);
  if (assists > 0) chips.push(<span key="a" className="text-aqua font-bold tnum">🅰️ {assists}</span>);
  if (yellow > 0)  chips.push(<span key="y" className="tnum">🟨 {yellow}</span>);
  if (red > 0)     chips.push(<span key="r" className="tnum">🟥 {red}</span>);
  if (!chips.length) return null;
  return <div className="flex items-center gap-2.5 text-[11px]">{chips}</div>;
}

// Tab lives in the URL (?tab=season|career|matches) so a view is shareable,
// survives a refresh, and works with the browser back button — like the
// competition page.
const TAB_SLUGS = ['season', 'career', 'matches'] as const;
const tabIndexFromParam = (raw: string | null): number => {
  const i = (TAB_SLUGS as readonly string[]).indexOf((raw ?? '').toLowerCase());
  return i < 0 ? 0 : i;
};

// Player profile keyed by an explicit id prop. Rendered by the /player/[id] path
// route (id from the URL path) and reused via the legacy redirect shim.
export default function PlayerView({ id }: { id: string }) {
  const params = useSearchParams();
  const { locale } = useApp();
  const router = useRouter();
  const [p, setP] = useState<PlayerFull | null>(null);
  const [loading, setLoading] = useState(true);
  const tab = tabIndexFromParam(params.get('tab'));
  const setTab = (i: number) => {
    const q = new URLSearchParams(params.toString());
    q.set('tab', TAB_SLUGS[i]);
    router.replace(playerHref(q.toString()), { scroll: false });
  };
  const isAr = locale === 'ar';

  useEffect(() => {
    if (!id) { setLoading(false); return; }
    setLoading(true);
    fetchPlayer(id).then(setP).finally(() => setLoading(false));
  }, [id]);

  // Real per-player title/description for search engines (see useDocumentMeta).
  const metaPos = p ? (localize(p.sub_position, locale) || localize(p.position, locale)) : '';
  const metaBorn = p?.birth_year ? `${isAr ? 'مواليد' : 'Born'} ${p.birth_year}` : '';
  // Mirrors the server's search description (_player_share_meta).
  useDocumentMeta(p ? localize(p.name, locale) : '', [
    p && localize(p.name, locale), metaPos, metaBorn, p?.current_club,
    isAr ? 'المباريات والأهداف والإحصائيات' : 'Matches, goals and stats',
  ].filter(Boolean).join(' · '));

  if (loading) return <Spinner />;
  if (!p) return <div className="p-8 text-center text-hint">{isAr ? 'اللاعب غير موجود' : 'Player not found'}</div>;

  const name = localize(p.name, locale);
  const monogram = name.split(/\s+/).map(w => w[0]).slice(0, 2).join('');
  const pos = localize(p.sub_position, locale) || localize(p.position, locale);
  const gk = p.is_goalkeeper ?? false;   // clean sheets shown only for keepers

  // Career tab: flatten every (season, competition) the player featured in into
  // one list, newest season first (the feed already orders career that way).
  const careerRows = (p.career ?? []).flatMap(c =>
    (c.competitions ?? []).map(comp => ({ comp, season: c.season, club: c.club, alt: c.alt_name, age: c.age, current: c.current })));

  const cs: PlayerSeasonStats | undefined = p.current_season;
  const matches: PlayerMatch[] = p.matches ?? [];

  const tabs = [
    { label: isAr ? 'هذا الموسم' : 'This season', icon: '📅' },
    { label: isAr ? 'المسيرة'    : 'Career',      icon: '📊' },
    { label: isAr ? 'المباريات'  : 'Matches',     icon: '⚽' },
  ];

  return (
    <div className="min-h-screen bg-darkBg pb-24">
      <div className="sticky top-[var(--header-h,0px)] z-30 bg-cardBg/90 backdrop-blur border-b border-bdr flex items-center gap-3 px-4 py-3">
        <button onClick={() => router.back()} className="text-aqua text-xl font-bold">‹</button>
        <span className="flex-1 text-aqua font-bold text-sm truncate">{name}</span>
      </div>

      {/* Hero */}
      <div className="relative overflow-hidden bg-gradient-to-b from-cardBg to-cardBg2 border-b border-bdr p-5">
        <div className="absolute -left-10 -top-10 w-44 h-44 rounded-full bg-[radial-gradient(circle,rgb(var(--gold-rgb)/0.16),transparent_65%)]" />
        <div className="relative flex items-center gap-4">
          {p.photo
            ? <img src={cloudinaryUrl(p.photo, 160)} alt={name} className="w-20 h-20 rounded-2xl object-cover" />
            : <div className="w-20 h-20 rounded-2xl grid place-items-center text-2xl font-black text-on-accent bg-gradient-to-br from-aqua to-aqua/70 shadow-[0_10px_26px_-8px_rgb(var(--accent-rgb))]">{monogram}</div>}
          <div>
            <h1 className="text-xl font-extrabold">{name}</h1>
            <div className="flex flex-wrap gap-1.5 mt-2">
              {pos && <span className="text-[11px] text-teal bg-cardBg2 border border-bdr rounded-full px-2.5 py-0.5">{pos}</span>}
              <span className="text-[11px] text-teal bg-cardBg2 border border-bdr rounded-full px-2.5 py-0.5 tnum">{isAr ? 'مواليد' : 'Born'} {p.birth_year}</span>
            </div>
            {p.current_club && (() => {
              const alt = localize(p.current_alt, locale);
              return (
                <div className="flex flex-wrap gap-1.5 mt-1.5">
                  <span className="text-[11px] text-gold bg-gold/10 border border-gold/30 rounded-full px-2.5 py-0.5">
                    ◆ {p.current_club}{alt ? ` · ${alt}` : ''}
                  </span>
                </div>
              );
            })()}
          </div>
        </div>
      </div>

      {/* Tabs */}
      <div className="sticky top-[calc(var(--header-h,0px)+49px)] z-20">
        <TabStrip tabs={tabs} current={tab} onChange={setTab} />
      </div>

      {/* ── This season ── */}
      {tab === 0 && (
        <div className="p-4 space-y-3">
          {cs && localize(cs.season, locale) && (
            <p className="text-hint text-xs tnum">{localize(cs.season, locale)}</p>
          )}
          {cs && (cs.appearances || cs.goals || cs.assists || cs.yellow_cards || cs.red_cards || cs.clean_sheets) ? (
            <StatGrid s={cs} cs={gk ? (cs.clean_sheets ?? 0) : undefined} isAr={isAr} />
          ) : (
            <p className="text-hint text-sm text-center py-10">
              {isAr ? 'لم يشارك في أي مباراة هذا الموسم' : 'No matches played this season yet'}
            </p>
          )}
        </div>
      )}

      {/* ── Career (totals + per competition) ── */}
      {tab === 1 && (
        <div className="p-4 space-y-4">
          <div>
            <h2 className="text-text font-bold text-sm mb-2">{isAr ? 'الإجمالي' : 'Career total'}</h2>
            <StatGrid s={{ appearances: p.appearances, goals: p.goals, assists: p.assists, yellow_cards: p.yellow_cards ?? 0, red_cards: p.red_cards ?? 0 }} cs={gk ? (p.clean_sheets ?? 0) : undefined} isAr={isAr} />
          </div>

          {/* Penalties in play (shootouts not counted); saves only for a keeper. */}
          {p.penalties && (p.penalties.scored + p.penalties.missed + p.penalties.saved > 0) && (
            <div>
              <h2 className="text-text font-bold text-sm mb-2">🎯 {isAr ? 'ضربات الجزاء' : 'Penalties'}</h2>
              <div className="grid grid-cols-3 gap-2">
                <StatCard v={p.penalties.scored} label={isAr ? 'سجّل' : 'Scored'} color="text-win" />
                <StatCard v={p.penalties.missed} label={isAr ? 'أهدر' : 'Missed'} color="text-loss" />
                {(gk || p.penalties.saved > 0) && <StatCard v={p.penalties.saved} label={isAr ? 'تصدّى' : 'Saved'} color="text-aqua" />}
              </div>
            </div>
          )}

          <div>
            <h2 className="text-text font-bold text-sm mb-2">{isAr ? 'حسب البطولة' : 'By competition'}</h2>
            {careerRows.length === 0 ? (
              <p className="text-hint text-sm text-center py-6">{isAr ? 'لا توجد بيانات' : 'No data yet'}</p>
            ) : (
              <div className="space-y-2">
                {careerRows.map(({ comp, season, club, alt, age }, i) => (
                  <div key={i} className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-xl p-3">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-text text-sm font-bold truncate">{localize(comp.name, locale)}</p>
                        <p className="text-hint text-[11px] tnum truncate">
                          {[club, localize(alt, locale), localize(age, locale), localize(season, locale)].filter(Boolean).join(' · ')}
                        </p>
                      </div>
                      <span className="text-text font-bold text-sm tnum flex-shrink-0">{comp.appearances}<span className="text-hint text-[10px]"> {isAr ? 'م' : 'ap'}</span></span>
                    </div>
                    <div className="mt-2">
                      <Contrib goals={comp.goals} assists={comp.assists} yellow={comp.yellow_cards ?? 0} red={comp.red_cards ?? 0} clean={gk ? (comp.clean_sheets ?? 0) : 0} />
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* ── Matches ── */}
      {tab === 2 && (
        <div className="p-4">
          {matches.length === 0 ? (
            <p className="text-hint text-sm text-center py-10">{isAr ? 'لا توجد مباريات' : 'No matches'}</p>
          ) : (
            <div className="space-y-2">
              {matches.map(m => {
                const homeSide = m.side === 'home';
                return (
                  <EntityLink key={m.id} entity="match" id={m.id}
                    className="block w-full text-start bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-xl p-3 transition-colors hover:border-aqua/30">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-hint text-[10px] tnum truncate">{localize(m.competition, locale)}</span>
                      <span className="text-hint text-[10px] tnum flex-shrink-0">{m.date}</span>
                    </div>
                    <div className="flex items-center gap-2 mt-1.5">
                      <div className={`flex items-center gap-1.5 flex-1 min-w-0 justify-end ${homeSide ? 'font-bold text-text' : 'text-hint'}`}>
                        <div className="flex flex-col min-w-0 items-end">
                          <span className="truncate text-sm text-end w-full">{localize(m.home.name, locale)}</span>
                          {m.home.alt && <span className="truncate text-[10px] text-hint text-end w-full font-normal">{localize(m.home.alt, locale)}</span>}
                        </div>
                        {m.home.logo ? <img src={cloudinaryUrl(m.home.logo, 48)} alt="" className="w-6 h-6 object-contain flex-shrink-0" /> : <span className="text-base">🛡️</span>}
                      </div>
                      <span className="text-text font-extrabold text-sm tnum flex-shrink-0 px-1">{m.home_score ?? '-'} : {m.away_score ?? '-'}</span>
                      <div className={`flex items-center gap-1.5 flex-1 min-w-0 ${!homeSide ? 'font-bold text-text' : 'text-hint'}`}>
                        {m.away.logo ? <img src={cloudinaryUrl(m.away.logo, 48)} alt="" className="w-6 h-6 object-contain flex-shrink-0" /> : <span className="text-base">🛡️</span>}
                        <div className="flex flex-col min-w-0">
                          <span className="truncate text-sm w-full">{localize(m.away.name, locale)}</span>
                          {m.away.alt && <span className="truncate text-[10px] text-hint w-full font-normal">{localize(m.away.alt, locale)}</span>}
                        </div>
                      </div>
                    </div>
                    {(m.goals > 0 || m.assists > 0 || m.yellow_cards > 0 || m.red_cards > 0 || (gk && m.clean_sheet)) && (
                      <div className="mt-2 pt-2 border-t border-bdr/40 flex justify-center">
                        <Contrib goals={m.goals} assists={m.assists} yellow={m.yellow_cards} red={m.red_cards} clean={gk && m.clean_sheet ? 1 : 0} />
                      </div>
                    )}
                  </EntityLink>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
