'use client';
import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { useRouter, usePathname, useSearchParams } from 'next/navigation';
import { useAdminAuth } from '@/context/AdminAuthContext';
import CompetitionSelect from './CompetitionSelect';
import ImportFromPhoto from './ImportFromPhoto';
import { useGroupTeamIds, useStageTeamIds } from '@/lib/useGroupTeamIds';
import { todayStr } from '@/lib/utils';
import {
  apiCompetitions, apiCompetitionTeams, apiCompetitionMatches, apiTeamPlayers, apiMatchVenues,
  apiCreateMatch, apiGetMatch, apiUpdateMatch, apiBulkUpdateMatches, apiBulkDeleteMatches, apiDeleteMatch, apiRestoreMatch,
  apiAddGoal, apiUpdateGoal, apiDeleteGoal,
  apiAddCard, apiUpdateCard, apiDeleteCard, apiSetLineup, apiSquadNewsDraft, apiAddSub, apiUpdateSub, apiDeleteSub,
  apiAddShootoutKick, apiUpdateShootoutKick, apiDeleteShootoutKick,
  apiAddMissedPen, apiUpdateMissedPen, apiDeleteMissedPen,
  apiStages, apiNotifyRound,
  type EntryCompetition, type EntryTeam, type EntryMatchRow, type EntryMatch, type EntryGoal,
  type EntryCard, type EntrySub, type EntryShootoutKick, type EntryMissedPen, type EntrySide, type EntryPlayer, type MStage,
} from '@/lib/adminApi';

type Loc = { ar: string; en: string };
const loc = (l?: Loc | null) => (l ? l.ar || l.en : '');

// A team's label showing the club's own name with its competition alternative
// name appended, the way the public view does (the club is the identity; the
// alias sits alongside). `name` already falls back to the club name, so when
// there is no alternative only the club name shows.
type TeamLike = { name?: Loc | null; club_name?: Loc | null };
const teamLabel = (t?: TeamLike) => {
  const name = loc(t?.name);
  const club = loc(t?.club_name);
  return club && club !== name ? `${club} — ${name}` : name;
};

// Loose enough that a search types the way people actually spell: alef and ya
// variants fold together and diacritics are ignored, so "الاهلى" finds "الأهلي".
const fold = (s: string) =>
  s.toLowerCase()
    .replace(/[ً-ْـ]/g, '')
    .replace(/[أإآٱ]/g, 'ا')
    .replace(/ى/g, 'ي')
    .replace(/ة/g, 'ه')
    .replace(/\s+/g, ' ')
    .trim();

const STATUS: { v: string; l: string }[] = [
  { v: 'scheduled', l: 'مجدولة' }, { v: 'live', l: 'مباشرة' },
  { v: 'completed', l: 'انتهت' }, { v: 'postponed', l: 'مؤجلة' }, { v: 'cancelled', l: 'ملغاة' },
];
const STATUS_L: Record<string, string> = Object.fromEntries(STATUS.map(s => [s.v, s.l]));

// A goal/penalty tally can't be negative. Keep the field from ever holding a
// minus sign (a number input still lets you type "-3"); empty stays empty so the
// score can be cleared. The backend clamps to 0-99 too, but the UI shouldn't
// show a value it will silently rewrite.
const nonNegScore = (v: string) => {
  if (v.trim() === '') return '';
  const n = Math.floor(Number(v));
  return Number.isFinite(n) && n > 0 ? String(n) : '0';
};

export default function MatchesEntry() {
  const { token, canEdit } = useAdminAuth();
  const [comps, setComps] = useState<EntryCompetition[]>([]);
  const [cid, setCid] = useState<number | null>(null);
  const [teams, setTeams] = useState<EntryTeam[]>([]);
  const [stages, setStages] = useState<MStage[]>([]);
  const [matches, setMatches] = useState<EntryMatchRow[]>([]);
  const [editing, setEditing] = useState<EntryMatch | null>(null);
  const [showNew, setShowNew] = useState(false);
  const [showImport, setShowImport] = useState(false);
  const [showSecondHalf, setShowSecondHalf] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [fTeam, setFTeam] = useState('');
  const [fWeek, setFWeek] = useState('');
  const [fStage, setFStage] = useState('');
  const [fGroup, setFGroup] = useState('');
  const [fDate, setFDate] = useState('');
  const [fStatus, setFStatus] = useState('');
  const [venues, setVenues] = useState<string[]>([]);
  const [directory, setDirectory] = useState<string[]>([]);

  // Bulk edit: select several matches (e.g. a whole round or a team's fixtures)
  // and change their date/time/venue/stage/group in one step instead of opening
  // each. bStage '' = leave placement alone; picking a stage sets it, and bGroup
  // ('' = no group) sets the group within that stage.
  const [bulkMode, setBulkMode] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bDate, setBDate] = useState('');
  const [bTime, setBTime] = useState('');
  const [bVenue, setBVenue] = useState('');
  const [bStage, setBStage] = useState('');
  const [bGroup, setBGroup] = useState('');
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkMsg, setBulkMsg] = useState<string | null>(null);
  const [bulkErr, setBulkErr] = useState<string | null>(null);
  const [confirmBulkDel, setConfirmBulkDel] = useState(false);
  const toggleSel = (id: number) =>
    setSelected(prev => { const s = new Set(prev); s.has(id) ? s.delete(id) : s.add(id); return s; });
  const exitBulk = () => {
    setBulkMode(false); setSelected(new Set());
    setBDate(''); setBTime(''); setBVenue(''); setBStage(''); setBGroup('');
    setBulkMsg(null); setBulkErr(null);
    setConfirmBulkDel(false);
  };

  useEffect(() => { if (token) apiCompetitions(token).then(setComps).catch(e => setErr(e.message)); }, [token]);
  // Venue suggestions: the grounds already used in the chosen competition first,
  // then every registered directory venue — picking a directory name links the
  // match to that venue on save, so new fixtures stop adding spelling variants.
  const refreshVenues = useCallback(() => {
    if (token && cid) apiMatchVenues(token, cid).then(d => {
      setVenues([...new Set([...d.venues, ...d.directory])]);
      setDirectory(d.directory);
    }).catch(() => {});
    else { setVenues([]); setDirectory([]); }
  }, [token, cid]);
  useEffect(() => { refreshVenues(); }, [refreshVenues]);

  const loadComp = useCallback((id: number) => {
    if (!token) return;
    setCid(id); setEditing(null); setShowNew(false); setShowSecondHalf(false); setStages([]);
    // Filters (team/week/group/date) belong to the competition being viewed —
    // clear them on switch so a stale group/week from the previous one doesn't
    // silently hide the new competition's matches. Also drop any bulk selection:
    // its match ids are from the OLD competition, and Apply is by id, so a stale
    // selection would silently edit the previous competition's matches.
    setFTeam(''); setFWeek(''); setFStage(''); setFGroup(''); setFDate(''); setFStatus('');
    setBulkMode(false); setSelected(new Set()); setConfirmBulkDel(false);
    setBDate(''); setBTime(''); setBVenue(''); setBStage(''); setBGroup('');
    setBulkMsg(null); setBulkErr(null);
    Promise.all([apiCompetitionTeams(token, id), apiCompetitionMatches(token, id), apiStages(token, id)])
      .then(([t, m, s]) => { setTeams(t); setMatches(m); setStages(s); })
      .catch(e => setErr(e.message));
  }, [token]);

  // The chosen competition lives in the URL (?cid=…), next to the tab, so Back,
  // a refresh or a bookmark lands on that competition's matches instead of
  // asking for season, competition and age again. The URL is the source of
  // truth: picking a competition only rewrites it, and this effect loads it.
  // replace, not push: switching competitions shouldn't fill the history.
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const urlCid = Number(params.get('cid')) || null;
  // Stable: CompetitionSelect calls onChange from an effect (auto-picking a
  // lone age), so a new function each render would re-fire it.
  const pickComp = useCallback((id: number | null) => {
    const p = new URLSearchParams(params.toString());
    if (id) p.set('cid', String(id)); else p.delete('cid');
    const qs = p.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  }, [params, pathname, router]);
  useEffect(() => {
    if (!token || urlCid === cid) return;
    if (urlCid) loadComp(urlCid);
    else { setCid(null); setTeams([]); setMatches([]); setEditing(null); setShowNew(false); }
  }, [token, urlCid, cid, loadComp]);

  const refreshMatches = useCallback(() => {
    if (!token || !cid) return;
    apiCompetitionMatches(token, cid).then(m => {
      setMatches(m);
      // Drop ticked ids that no longer exist (deleted/moved) so the bulk
      // "N محددة" count can't drift above what's actually on the list.
      setSelected(prev => {
        const live = new Set(m.map(x => x.id));
        const next = new Set([...prev].filter(id => live.has(id)));
        return next.size === prev.size ? prev : next;
      });
    }).catch(() => {});
  }, [token, cid]);

  const openMatch = (mid: number) => token && apiGetMatch(token, mid).then(setEditing).catch(e => setErr(e.message));

  const active = useMemo(() => matches.filter(m => !m.deleted_at), [matches]);
  const recentlyDeleted = useMemo(() => matches.filter(m => m.deleted_at), [matches]);

  // Stage filter options — the stages that actually have matches, in stage
  // order. Every stage numbers its rounds from 1, so with two or more stages the
  // round list below means nothing until a stage is picked; with one it's hidden.
  const stageOpts = useMemo(() => {
    const seen = new Map<number, string>();
    for (const m of active) {
      if (m.stage_id != null && !seen.has(m.stage_id))
        seen.set(m.stage_id, m.stage_name || `#${m.stage_id}`);
    }
    const order = new Map(stages.map((s, i) => [s.id, i]));
    return [...seen.entries()]
      .map(([id, name]) => ({ id, name }))
      .sort((a, b) => (order.get(a.id) ?? 1e9) - (order.get(b.id) ?? 1e9));
  }, [active, stages]);
  // The matches of the chosen stage: the round and group options come from
  // these, so stage 2's list doesn't offer stage 1's rounds or groups.
  const inStage = useMemo(
    () => (fStage ? active.filter(m => String(m.stage_id) === fStage) : active),
    [active, fStage]);

  // A competition can hold a few hundred matches, so the list is filtered here
  // rather than scrolled. Everything is already loaded, so this stays instant.
  const weeks = useMemo(() => {
    const seen = [...new Set(inStage.map(m => m.week).filter(Boolean))];
    return seen.sort((a, b) => (Number(a) || 0) - (Number(b) || 0) || a.localeCompare(b));
  }, [inStage]);

  // Group filter options — the groups that actually have matches, in stage/group
  // order. Empty (and the dropdown hidden) for a flat competition with no groups.
  const groups = useMemo(() => {
    const seen = new Map<number, string>();
    for (const m of inStage) {
      if (m.group_id != null && !seen.has(m.group_id))
        seen.set(m.group_id, m.group_name || `#${m.group_id}`);
    }
    const order = new Map<number, number>();
    let i = 0;
    for (const s of stages) for (const g of s.groups ?? []) order.set(g.id, i++);
    return [...seen.entries()]
      .map(([id, name]) => ({ id, name }))
      .sort((a, b) => (order.get(a.id) ?? 1e9) - (order.get(b.id) ?? 1e9)
        || a.name.localeCompare(b.name, 'ar'));
  }, [inStage, stages]);

  // Picking another stage drops a round or group that the new stage doesn't
  // have, instead of leaving the list silently empty.
  const pickStage = (v: string) => {
    setFStage(v);
    const ms = v ? active.filter(m => String(m.stage_id) === v) : active;
    if (fWeek && !ms.some(m => m.week === fWeek)) setFWeek('');
    if (fGroup && !ms.some(m => String(m.group_id) === fGroup)) setFGroup('');
  };

  // Status filter options — only the statuses that actually occur in this
  // competition's matches, in the canonical STATUS order (so a flat list with no
  // postponed/cancelled fixtures doesn't offer empty choices). Mirrors `groups`.
  const statuses = useMemo(() => {
    const present = new Set(active.map(m => m.status));
    return STATUS.filter(s => present.has(s.v));
  }, [active]);

  const shown = useMemo(() => {
    const q = fold(fTeam);
    return inStage.filter(m =>
      (!q || fold(teamLabel(m.home)).includes(q) || fold(teamLabel(m.away)).includes(q))
      && (!fWeek || m.week === fWeek)
      && (!fGroup || String(m.group_id) === fGroup)
      && (!fStatus || m.status === fStatus)
      && (!fDate || m.date === fDate));
  }, [inStage, fTeam, fWeek, fGroup, fStatus, fDate]);

  const filtering = Boolean(fTeam || fWeek || fStage || fGroup || fDate || fStatus);
  const clear = () => { setFTeam(''); setFWeek(''); setFStage(''); setFGroup(''); setFDate(''); setFStatus(''); };

  // The second-half generator is scoped to the selected stage and group only
  // (not the other transient filters): each stage and each group has its own
  // rounds and its own teams, so mirroring must stay within them — otherwise two
  // groups' (or stages') "round 1" merge and every group's teams show up.
  const secondHalfMatches = useMemo(
    () => (fGroup ? inStage.filter(m => String(m.group_id) === fGroup) : inStage),
    [inStage, fGroup]);
  const secondHalfScope = fGroup
    ? `مجموعة «${groups.find(g => String(g.id) === fGroup)?.name ?? ''}»`
    : fStage ? `«${stageOpts.find(s => String(s.id) === fStage)?.name ?? ''}»` : null;

  // Bulk selection works on the currently-shown (filtered) matches: filter to a
  // round or a team, tick them, then change date/time/venue together.
  const allShownSelected = shown.length > 0 && shown.every(m => selected.has(m.id));
  const toggleSelectAllShown = () =>
    setSelected(prev => {
      const s = new Set(prev);
      if (allShownSelected) shown.forEach(m => s.delete(m.id));
      else shown.forEach(m => s.add(m.id));
      return s;
    });

  // The groups offered in the bulk placement picker are those of the chosen
  // target stage (a group belongs to one stage), mirroring the new-match form.
  const bulkStage = stages.find(s => s.id === Number(bStage));
  const bulkGroups = bulkStage?.groups ?? [];

  const applyBulk = async () => {
    if (!token || selected.size === 0) return;
    setBulkErr(null); setBulkMsg(null); setBulkBusy(true);
    try {
      const patch: { date?: string; time?: string; venue?: string; stage_id?: number; group_id?: number | null } = {};
      if (bDate) patch.date = bDate;
      if (bTime) patch.time = bTime;
      if (bVenue.trim()) patch.venue = bVenue.trim();
      // Stage and group travel together: a group only exists inside its stage,
      // so no stage picked means placement is left untouched, and a stage with
      // an empty group clears the group.
      if (bStage) {
        patch.stage_id = Number(bStage);
        patch.group_id = bGroup ? Number(bGroup) : null;
      }
      const r = await apiBulkUpdateMatches(token, [...selected], patch);
      setBulkMsg(`✓ تم تحديث ${r.updated} مباراة`
        + (r.skipped ? ` · تُخطّيت ${r.skipped} (مباراة مكرّرة في الدور)` : ''));
      setSelected(new Set());
      setBDate(''); setBTime(''); setBVenue(''); setBStage(''); setBGroup('');
      refreshMatches(); refreshVenues();
    } catch (e) { setBulkErr(e instanceof Error ? e.message : 'خطأ'); }
    finally { setBulkBusy(false); }
  };

  // Soft-delete every selected match at once — filter to a round, tick them all,
  // then clear it in one step. Restorable from the "recently deleted" list below.
  const deleteBulk = async () => {
    if (!token || selected.size === 0) return;
    setBulkErr(null); setBulkMsg(null); setBulkBusy(true);
    try {
      const r = await apiBulkDeleteMatches(token, [...selected]);
      setBulkMsg(`✓ تم حذف ${r.deleted} مباراة — قابلة للاسترداد خلال 24 ساعة`);
      setSelected(new Set()); setConfirmBulkDel(false);
      refreshMatches();
    } catch (e) { setBulkErr(e instanceof Error ? e.message : 'خطأ'); }
    finally { setBulkBusy(false); }
  };

  const restoreFromList = async (mid: number) => {
    if (!token) return;
    try { await apiRestoreMatch(token, mid); refreshMatches(); }
    catch (e) { setErr(e instanceof Error ? e.message : 'خطأ في الاسترداد'); }
  };

  if (editing) {
    return <MatchEditor token={token!} match={editing} teams={teams} stages={stages}
      venues={venues} onVenueSaved={refreshVenues} canEdit={canEdit}
      onChange={setEditing} onBack={() => { setEditing(null); refreshMatches(); }} />;
  }

  return (
    <div className="space-y-4">
      {err && <p className="text-loss text-xs bg-loss/10 border border-loss/30 rounded-lg px-3 py-2">{err}</p>}

      <div>
        <label className="block text-teal text-xs font-bold mb-1.5">اختر البطولة</label>
        <CompetitionSelect
          options={comps.map(c => ({ id: c.id, season: c.season, name: loc(c.name), age: c.age, sector: loc(c.sector) }))}
          value={cid}
          onChange={pickComp}
        />
      </div>

      {cid && (
        <>
          <p className="text-hint text-xs">
            {filtering ? `${shown.length} من ${active.length} مباراة` : `${active.length} مباراة`}
          </p>

          <div className="bg-cardBg border border-bdr rounded-xl p-3 space-y-2">
            <input value={fTeam} onChange={e => setFTeam(e.target.value)}
              placeholder="ابحث باسم فريق…" className={inputCls} />
            {stageOpts.length > 1 && (
              <select value={fStage} onChange={e => pickStage(e.target.value)} className={inputCls}>
                <option value="">كل الأدوار</option>
                {stageOpts.map(s => <option key={s.id} value={String(s.id)}>{s.name}</option>)}
              </select>
            )}
            {groups.length > 0 && (
              <select value={fGroup} onChange={e => setFGroup(e.target.value)} className={inputCls}>
                <option value="">كل المجموعات</option>
                {groups.map(g => <option key={g.id} value={String(g.id)}>{g.name}</option>)}
              </select>
            )}
            {statuses.length > 1 && (
              <select value={fStatus} onChange={e => setFStatus(e.target.value)} className={inputCls}>
                <option value="">كل الحالات</option>
                {statuses.map(s => <option key={s.v} value={s.v}>{s.l}</option>)}
              </select>
            )}
            <div className="grid grid-cols-2 gap-2">
              <select value={fWeek} onChange={e => setFWeek(e.target.value)} className={inputCls}>
                <option value="">كل الجولات</option>
                {weeks.map(w => <option key={w} value={w}>الجولة {w}</option>)}
              </select>
              <input type="date" value={fDate} onChange={e => setFDate(e.target.value)}
                className={inputCls} />
            </div>
            {filtering && (
              <button onClick={clear} className="text-hint text-[11px] font-bold">✕ مسح الفلاتر</button>
            )}
          </div>

          {/* Broadcasting to users is editorial, so only editors+ see it. */}
          {canEdit && <RoundNotify token={token!} cid={cid} matches={active} />}

          {/* The new-match toggle sits right above the list — so entering
              several matches in a row keeps it within reach instead of scrolling
              back up past the filters, especially on small screens. */}
          <div className="grid grid-cols-2 gap-2">
            <button onClick={() => { setShowNew(s => !s); setShowImport(false); setShowSecondHalf(false); }}
              className={`font-bold text-xs px-4 py-2.5 rounded-xl border transition-colors ${
                showNew
                  ? 'border-loss text-loss hover:bg-loss/10'
                  : 'border-dashed border-bdr text-teal hover:border-aqua hover:text-aqua'
              }`}>
              {showNew ? '✕ إلغاء' : '+ مباراة جديدة'}
            </button>
            <button onClick={() => { setShowImport(s => !s); setShowNew(false); setShowSecondHalf(false); }}
              className={`font-bold text-xs px-4 py-2.5 rounded-xl border transition-colors ${
                showImport
                  ? 'border-loss text-loss hover:bg-loss/10'
                  : 'border-dashed border-bdr text-teal hover:border-aqua hover:text-aqua'
              }`}>
              {showImport ? '✕ إلغاء' : '📷 من صورة'}
            </button>
          </div>

          {showNew && <NewMatch token={token!} cid={cid} teams={teams} stages={stages}
            venues={venues}
            onDone={() => { setShowNew(false); refreshMatches(); refreshVenues(); }} />}

          {showImport && <ImportFromPhoto token={token!} cid={cid} teams={teams} stages={stages}
            venues={venues} directory={directory} existing={active}
            onCreated={() => { refreshMatches(); refreshVenues(); }}
            onCancel={() => setShowImport(false)} />}

          {/* Bulk edit: reschedule a whole round or move a team's fixtures in one
              step. Filter to the matches, tick them, then set date/time/venue.
              Mass edit/delete is editor-only (the backend rejects a clerk with
              403), so a clerk never sees the control. */}
          {canEdit && active.length > 0 && (
            <button onClick={() => (bulkMode ? exitBulk() : (setBulkMode(true), setShowSecondHalf(false)))}
              className={`w-full font-bold text-xs px-4 py-2.5 rounded-xl border transition-colors ${
                bulkMode
                  ? 'border-loss text-loss hover:bg-loss/10'
                  : 'border-dashed border-bdr text-teal hover:border-aqua hover:text-aqua'
              }`}>
              {bulkMode ? '✕ إنهاء التحديد الجماعي' : '✎ تحديد جماعي (تعديل / حذف)'}
            </button>
          )}

          {/* Generate the return leg (second half): mirror every existing round
              with home/away swapped onto new rounds whose number/date/time the
              editor sets. Editor-only, like the bulk tools. */}
          {canEdit && active.length > 0 && (
            <button onClick={() => {
                if (showSecondHalf) { setShowSecondHalf(false); return; }
                setShowSecondHalf(true); setShowNew(false); setShowImport(false); exitBulk();
              }}
              className={`w-full font-bold text-xs px-4 py-2.5 rounded-xl border transition-colors ${
                showSecondHalf
                  ? 'border-loss text-loss hover:bg-loss/10'
                  : 'border-dashed border-bdr text-teal hover:border-aqua hover:text-aqua'
              }`}>
              {showSecondHalf ? '✕ إلغاء إنشاء النصف الثاني' : '⇄ إنشاء النصف الثاني (عكس الذهاب)'}
            </button>
          )}

          {showSecondHalf && (
            <SecondHalfGenerator token={token!} cid={cid} matches={secondHalfMatches} venues={venues}
              scopeLabel={secondHalfScope} hasGroups={groups.length > 0} groupSelected={Boolean(fGroup)}
              onDone={() => { refreshMatches(); refreshVenues(); }}
              onClose={() => setShowSecondHalf(false)} />
          )}

          {bulkMode && (
            <div className="bg-cardBg2 border border-aqua/30 rounded-2xl p-4 space-y-3">
              <div className="flex items-center justify-between">
                <label className="flex items-center gap-2 text-teal text-xs cursor-pointer">
                  <input type="checkbox" checked={allShownSelected} onChange={toggleSelectAllShown} />
                  تحديد كل الظاهر ({shown.length})
                </label>
                <span className="text-hint text-[11px] font-bold">{selected.size} محددة</span>
              </div>
              <p className="text-hint text-[11px] leading-relaxed">
                اترك الحقل فارغًا لعدم تغييره. تغيير الوقت وحده يُبقي تاريخ كل مباراة كما هو.
              </p>
              <div className="grid grid-cols-2 gap-2">
                {field('التاريخ', <input type="date" value={bDate} onChange={e => setBDate(e.target.value)} className={inputCls} />)}
                {field('الوقت', <input type="time" value={bTime} onChange={e => setBTime(e.target.value)} className={inputCls} />)}
              </div>
              {field('الملعب', <input value={bVenue} onChange={e => setBVenue(e.target.value)} list={VENUES_LIST_ID} placeholder="اسم الملعب" className={inputCls} />)}
              <VenuesDatalist venues={venues} />
              {/* Stage / group placement — file a whole imported round under its
                  real stage (and group). Picking a stage resets the group; a
                  stage with groups defaults to "no group" until one is chosen. */}
              {stages.length > 0 && (
                <div className="grid grid-cols-2 gap-2">
                  {field('الدور', (
                    <select value={bStage} onChange={e => { setBStage(e.target.value); setBGroup(''); }} className={inputCls}>
                      <option value="">— بدون تغيير</option>
                      {stages.map(s => <option key={s.id} value={s.id}>{s.name_ar || s.name_en || s.type}</option>)}
                    </select>
                  ))}
                  {bStage && bulkGroups.length > 0 ? field('المجموعة', (
                    <select value={bGroup} onChange={e => setBGroup(e.target.value)} className={inputCls}>
                      <option value="">بدون مجموعة</option>
                      {bulkGroups.map(g => <option key={g.id} value={g.id}>{g.name_ar || g.name_en || `Group ${g.id}`}</option>)}
                    </select>
                  )) : <div />}
                </div>
              )}
              {bulkErr && <p className="text-loss text-xs">{bulkErr}</p>}
              {bulkMsg && <p className="text-win text-[11px] bg-win/10 border border-win/30 rounded-lg px-3 py-2">{bulkMsg}</p>}
              <button onClick={applyBulk}
                disabled={bulkBusy || selected.size === 0 || (!bDate && !bTime && !bVenue.trim() && !bStage)}
                className="w-full bg-aqua text-on-accent font-extrabold py-2.5 rounded-xl disabled:opacity-50">
                {bulkBusy ? 'جارٍ التطبيق…' : `تطبيق على ${selected.size} مباراة`}
              </button>

              {/* Mass delete — clear a whole round whose fixtures changed. Uses
                  the same selection; each match is restorable for 24 hours. */}
              <div className="pt-3 border-t border-bdr/60">
                {!confirmBulkDel ? (
                  <button onClick={() => { setConfirmBulkDel(true); setBulkMsg(null); setBulkErr(null); }}
                    disabled={selected.size === 0}
                    className="w-full text-loss text-xs font-bold border border-loss/40 rounded-xl py-2.5 hover:bg-loss/10 disabled:opacity-40">
                    🗑️ حذف المحدد ({selected.size})
                  </button>
                ) : (
                  <div className="space-y-2">
                    <p className="text-loss text-xs leading-relaxed">
                      حذف {selected.size} مباراة؟ تختفي فورًا من الجمهور والترتيب، وتبقى قابلة للاسترداد خلال 24 ساعة.
                    </p>
                    <div className="flex items-center gap-2">
                      <button onClick={() => setConfirmBulkDel(false)} className="flex-1 text-hint text-xs font-bold px-3 py-2 border border-bdr rounded-lg">إلغاء</button>
                      <button onClick={deleteBulk} disabled={bulkBusy}
                        className="flex-1 bg-loss text-white font-bold px-4 py-2 rounded-lg text-sm disabled:opacity-50">
                        {bulkBusy ? 'جارٍ الحذف…' : 'تأكيد الحذف'}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}

          <div className="space-y-2">
            {shown.map(m => {
              const sel = selected.has(m.id);
              return (
              <button key={m.id} onClick={() => (bulkMode ? toggleSel(m.id) : openMatch(m.id))}
                className={`w-full bg-gradient-to-b from-cardBg to-cardBg2 border rounded-xl p-3 text-start transition-colors ${
                  bulkMode && sel ? 'border-aqua bg-aqua/5' : 'border-bdr hover:border-aqua/40'
                }`}>
                <div className="flex items-center gap-2">
                  {bulkMode && (
                    <span className={`w-5 h-5 rounded-md border grid place-items-center text-[11px] flex-shrink-0 ${
                      sel ? 'bg-aqua border-aqua text-on-accent' : 'border-bdr text-transparent'
                    }`}>✓</span>
                  )}
                  <div className="flex-1 text-sm font-medium truncate text-end">{teamLabel(m.home)}</div>
                  <div className="flex flex-col items-center min-w-[64px]">
                    {m.home_score != null
                      ? <span className="text-aqua font-extrabold tnum bg-darkBg border border-bdr rounded-lg px-2.5 py-0.5">{m.home_score} - {m.away_score}</span>
                      : <span className="text-hint tnum text-xs">{m.date ? (m.time || '--:--') : 'غير محدد'}</span>}
                    <span className="text-[9px] text-hint mt-1">{STATUS_L[m.status] ?? m.status}</span>
                  </div>
                  <div className="flex-1 text-sm font-medium truncate">{teamLabel(m.away)}</div>
                </div>
                {/* Group, round, date and venue — so two meetings of the same
                    pair are told apart, and a multi-group competition shows which
                    group each fixture belongs to. Each part is omitted when empty. */}
                <p className="text-hint text-[10px] tnum text-center mt-1.5">
                  {[
                    m.group_name,
                    m.week && `الجولة ${m.week}`,
                    m.date || 'غير محدد',
                    m.venue,
                  ].filter(Boolean).join(' · ')}
                </p>
              </button>
              );
            })}
            {active.length === 0 && <p className="text-hint text-sm text-center py-6">لا توجد مباريات — أضف واحدة</p>}
            {active.length > 0 && shown.length === 0 && (
              <p className="text-hint text-sm text-center py-6">لا نتائج مطابقة للفلاتر</p>
            )}
          </div>

          {recentlyDeleted.length > 0 && (
            <div className="space-y-2 pt-2 border-t border-bdr/50">
              <p className="text-hint text-[11px] font-bold">محذوفة مؤخراً (قابلة للاسترداد خلال 24 ساعة)</p>
              {recentlyDeleted.map(m => (
                <div key={m.id} className="bg-cardBg border border-loss/20 rounded-xl p-3 opacity-60">
                  <div className="flex items-center gap-2">
                    <div className="flex-1 text-sm text-hint truncate text-end line-through">{teamLabel(m.home)}</div>
                    <div className="text-hint text-xs tnum min-w-[64px] text-center">
                      {m.home_score != null ? `${m.home_score} - ${m.away_score}` : (m.date || 'غير محدد')}
                    </div>
                    <div className="flex-1 text-sm text-hint truncate line-through">{teamLabel(m.away)}</div>
                    <button onClick={() => restoreFromList(m.id)}
                      className="flex-shrink-0 text-gold text-[11px] font-bold border border-gold/40 rounded-lg px-2.5 py-1 hover:bg-gold/10">
                      استعادة
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function field(label: string, node: React.ReactNode) {
  return <div><label className="block text-teal text-[11px] font-bold mb-1">{label}</label>{node}</div>;
}
const inputCls = "w-full bg-darkBg border border-bdr rounded-lg px-3 py-2 text-text text-sm outline-none focus:border-aqua";

// Shared suggestion list of venue names already used on matches. A native
// <datalist> filters as the user types yet still allows any new name through.
const VENUES_LIST_ID = "match-venues";
function VenuesDatalist({ venues }: { venues: string[] }) {
  return <datalist id={VENUES_LIST_ID}>{venues.map(v => <option key={v} value={v} />)}</datalist>;
}

function NewMatch({ token, cid, teams, stages, venues, onDone }: { token: string; cid: number; teams: EntryTeam[]; stages: MStage[]; venues: string[]; onDone: () => void }) {
  const today = todayStr();
  const [f, setF] = useState({ home_team_id: '', away_team_id: '', date: today, time: '18:00', week: '', venue: '', status: 'scheduled', stage_id: '', group_id: '' });
  const [tbd, setTbd] = useState(false);
  const [err, setErr] = useState<string | null>(null); const [busy, setBusy] = useState(false);
  const set = (k: string, v: string) => setF(prev => ({ ...prev, [k]: v }));

  const selectedStage = stages.find(s => s.id === Number(f.stage_id));
  const stageGroups = selectedStage?.groups ?? [];
  const isGroupStage = selectedStage?.type === 'group';

  const submit = async () => {
    setErr(null); setBusy(true);
    const selectedGroup = stageGroups.find(g => g.id === Number(f.group_id));
    try {
      await apiCreateMatch(token, cid, {
        home_team_id: Number(f.home_team_id), away_team_id: Number(f.away_team_id),
        date: tbd ? '' : f.date, time: tbd ? '' : f.time, week: f.week, venue: f.venue, status: f.status,
        stage_id: f.stage_id ? Number(f.stage_id) : undefined,
        group_id: f.group_id ? Number(f.group_id) : undefined,
        round: selectedGroup ? (selectedGroup.name_ar || selectedGroup.name_en || '') : undefined,
      });
      onDone();
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); } finally { setBusy(false); }
  };

  // Scope the team pickers to the chosen group: a grouped stage only plays teams
  // in that group, so a group match must pick from its own teams, not the whole
  // competition. Falls back to all teams for a flat stage (no group).
  const { ids: groupTeamIds, loading: groupTeamsLoading } = useGroupTeamIds(token, f.group_id);
  // A league / knockout stage that names its teams scopes the pickers the same
  // way (a group, when picked, is narrower still).
  const { ids: stageTeamIds, loading: stageTeamsLoading } =
    useStageTeamIds(token, f.stage_id, selectedStage?.team_count ?? 0);
  // Filtered to the group / stage once loaded; empty (not all-teams) while a
  // set is in flight, so an outside team can't be picked in that window.
  const scope = groupTeamIds ?? stageTeamIds;
  const teamChoices = scope
    ? teams.filter(t => scope.has(t.id))
    : (groupTeamsLoading || stageTeamsLoading ? [] : teams);
  const teamOpts = <>{teamChoices.map(t => <option key={t.id} value={t.id}>{teamLabel(t)}</option>)}</>;
  return (
    <div className="bg-cardBg2 border border-aqua/30 rounded-2xl p-4 space-y-3">
      <div className="grid grid-cols-2 gap-3">
        {/* Row 1: Stage + Group (group slot kept to hold the column even when empty) */}
        {stages.length > 0 && <>
          {field('الدور', (
            <select value={f.stage_id} onChange={e => setF(p => ({ ...p, stage_id: e.target.value, group_id: '', home_team_id: '', away_team_id: '' }))} className={inputCls}>
              <option value="">— اختر الدور</option>
              {stages.map(s => <option key={s.id} value={s.id}>{s.name_ar || s.name_en || s.type}</option>)}
            </select>
          ))}
          {isGroupStage && stageGroups.length > 0 ? field('المجموعة', (
            <select value={f.group_id} onChange={e => setF(p => ({ ...p, group_id: e.target.value, home_team_id: '', away_team_id: '' }))} className={inputCls}>
              <option value="">— اختر المجموعة</option>
              {stageGroups.map(g => <option key={g.id} value={g.id}>{g.name_ar || g.name_en || `Group ${g.id}`}</option>)}
            </select>
          )) : <div />}
        </>}
        {/* Row 2: Teams */}
        {field('الفريق المضيف', <select value={f.home_team_id} onChange={e => set('home_team_id', e.target.value)} className={inputCls}><option value="">—</option>{teamOpts}</select>)}
        {field('الفريق الضيف', <select value={f.away_team_id} onChange={e => set('away_team_id', e.target.value)} className={inputCls}><option value="">—</option>{teamOpts}</select>)}
        {field('التاريخ', <input type="date" value={f.date} disabled={tbd} onChange={e => set('date', e.target.value)} className={inputCls + (tbd ? ' opacity-40' : '')} />)}
        {field('الوقت', <input type="time" value={f.time} disabled={tbd} onChange={e => set('time', e.target.value)} className={inputCls + (tbd ? ' opacity-40' : '')} />)}
        {field('الجولة', <input value={f.week} onChange={e => set('week', e.target.value)} placeholder="27" className={inputCls} />)}
        {field('الحالة', <select value={f.status} onChange={e => set('status', e.target.value)} className={inputCls}>{STATUS.map(s => <option key={s.v} value={s.v}>{s.l}</option>)}</select>)}
        <div className="col-span-2">{field('الملعب', <input value={f.venue} onChange={e => set('venue', e.target.value)} list={VENUES_LIST_ID} placeholder="اسم الملعب (اختياري)" className={inputCls} />)}</div>
      </div>
      <VenuesDatalist venues={venues} />
      <label className="flex items-center gap-2 text-teal text-xs cursor-pointer">
        <input type="checkbox" checked={tbd} onChange={e => setTbd(e.target.checked)} />
        التاريخ غير محدد بعد (مباراة مؤكدة بدون موعد)
      </label>
      {err && <p className="text-loss text-xs">{err}</p>}
      <button onClick={submit} disabled={busy || !f.home_team_id || !f.away_team_id || (isGroupStage && !f.group_id)}
        className="w-full bg-aqua text-on-accent font-extrabold py-2.5 rounded-xl disabled:opacity-50">
        {busy ? 'جارٍ الحفظ…' : 'إنشاء المباراة'}
      </button>
    </div>
  );
}

// Generate the second half (return leg) of a double round-robin: take every
// existing round and create a mirror round with home/away swapped, under new
// round numbers and dates the editor sets. Venue is left blank and status is
// scheduled; first-half matches are never touched. A swapped fixture that
// already exists (same stage + swapped pair) is skipped, so running it twice is
// safe — dedup uses the very key the backend's create guard uses.
type ShRow = { include: boolean; newWeek: string; date: string; time: string };
function SecondHalfGenerator({ token, cid, matches, venues, scopeLabel, hasGroups, groupSelected, onDone, onClose }: {
  token: string; cid: number; matches: EntryMatchRow[]; venues: string[];
  scopeLabel?: string | null; hasGroups?: boolean; groupSelected?: boolean;
  onDone: () => void; onClose: () => void;
}) {
  // Existing rounds, in the same numeric-first order the filters use. Matches
  // with no round number can't be placed on a mirror round, so they're excluded
  // (and flagged below).
  const rounds = useMemo(() => {
    const byWeek = new Map<string, EntryMatchRow[]>();
    for (const m of matches) {
      if (!m.week) continue;
      const list = byWeek.get(m.week);
      if (list) list.push(m); else byWeek.set(m.week, [m]);
    }
    return [...byWeek.entries()]
      .map(([week, ms]) => ({ week, matches: ms }))
      .sort((a, b) => (Number(a.week) || 0) - (Number(b.week) || 0) || a.week.localeCompare(b.week));
  }, [matches]);
  const noWeekCount = useMemo(() => matches.filter(m => !m.week).length, [matches]);

  // The teams that play in this competition, derived from the fixtures. Each
  // gets a home-ground field; when a team is the (new) home side on a mirror
  // match, that ground fills its venue. Sorted by name for a stable list.
  const teamsInComp = useMemo(() => {
    const m = new Map<number, string>();
    for (const x of matches) {
      if (!m.has(x.home.id)) m.set(x.home.id, teamLabel(x.home));
      if (!m.has(x.away.id)) m.set(x.away.id, teamLabel(x.away));
    }
    return [...m.entries()].map(([id, name]) => ({ id, name }))
      .sort((a, b) => a.name.localeCompare(b.name, 'ar'));
  }, [matches]);

  // Prefill each team's ground from the first half: the venue it most often
  // played on while at home. Saves typing when the ground is already on record;
  // still editable, and teams with no home venue yet start blank.
  const defaultVenues = useMemo(() => {
    const byTeam = new Map<number, Map<string, number>>();
    for (const x of matches) {
      const v = (x.venue || '').trim();
      if (!v) continue;
      const counts = byTeam.get(x.home.id) ?? new Map<string, number>();
      counts.set(v, (counts.get(v) || 0) + 1);
      byTeam.set(x.home.id, counts);
    }
    const out: Record<number, string> = {};
    for (const [tid, counts] of byTeam)
      out[tid] = [...counts.entries()].sort((a, b) => b[1] - a[1])[0][0];
    return out;
  }, [matches]);

  // Team ground overrides. User edits (prev) win over the first-half prefill so
  // a reload can't clobber what was typed.
  const [teamVenues, setTeamVenues] = useState<Record<number, string>>({});
  useEffect(() => { setTeamVenues(prev => ({ ...defaultVenues, ...prev })); }, [defaultVenues]);
  const [venuesOpen, setVenuesOpen] = useState(true);
  const venuesFilled = teamsInComp.filter(t => (teamVenues[t.id] || '').trim()).length;

  // The pairings that already exist (stage + ordered pair), so a mirror that was
  // already created is skipped. Mirror key of a source match is the swapped pair.
  const existingKeys = useMemo(
    () => new Set(matches.map(m => `${m.stage_id}|${m.home.id}|${m.away.id}`)), [matches]);

  const [rows, setRows] = useState<Record<string, ShRow>>({});
  // Seed a row per round once it appears: new round number auto-filled as
  // (source + number of rounds) when the labels are plain numbers — so 1→8 … 7→14
  // for a 7-round half — and left blank for non-numeric labels. Date/time blank.
  useEffect(() => {
    setRows(prev => {
      const next = { ...prev };
      for (const r of rounds) {
        if (next[r.week]) continue;
        const n = Number(r.week);
        const auto = Number.isInteger(n) && String(n) === r.week ? String(n + rounds.length) : '';
        next[r.week] = { include: true, newWeek: auto, date: '', time: '' };
      }
      return next;
    });
  }, [rounds]);
  const setRow = (week: string, patch: Partial<ShRow>) =>
    setRows(prev => ({ ...prev, [week]: { ...prev[week], ...patch } }));

  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [result, setResult] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const included = rounds.filter(r => rows[r.week]?.include);
  const totalToCreate = included.reduce((s, r) => s + r.matches.length, 0);

  const generate = async () => {
    setErr(null); setResult(null);
    // Every included round needs a target number, else its mirror matches would
    // all land with no round and be impossible to tell apart.
    if (included.some(r => !rows[r.week]?.newWeek.trim())) {
      setErr('أدخل رقم الجولة الجديدة لكل جولة محددة'); return;
    }
    setBusy(true);
    const seen = new Set(existingKeys);
    let created = 0, skipped = 0, failed = 0, done = 0;
    let firstError: string | null = null;
    setProgress({ done, total: totalToCreate });
    for (const r of included) {
      const cfg = rows[r.week];
      for (const m of r.matches) {
        const key = `${m.stage_id}|${m.away.id}|${m.home.id}`; // swapped pair
        if (seen.has(key)) { skipped++; done++; setProgress({ done, total: totalToCreate }); continue; }
        try {
          // The new home side is the old away team; fill its ground if set.
          const venue = (teamVenues[m.away.id] || '').trim();
          await apiCreateMatch(token, cid, {
            home_team_id: m.away.id, away_team_id: m.home.id,
            date: cfg.date, time: cfg.time, week: cfg.newWeek.trim(),
            venue, status: 'scheduled',
            stage_id: m.stage_id ?? undefined,
            group_id: m.group_id ?? undefined,
          });
          seen.add(key); created++;
        } catch (e) {
          const msg = e instanceof Error ? e.message : 'خطأ';
          // The backend's duplicate guard is a backstop for the client-side skip.
          if (msg.includes('موجودة بالفعل')) skipped++;
          else { failed++; if (!firstError) firstError = msg; }
        }
        done++; setProgress({ done, total: totalToCreate });
      }
    }
    setBusy(false); setProgress(null);
    setResult(`✓ تم إنشاء ${created} مباراة`
      + (skipped ? ` · تُخطّيت ${skipped} (موجودة بالفعل)` : '')
      + (failed ? ` · فشل ${failed}` : ''));
    if (firstError) setErr(firstError);
    onDone();
  };

  if (rounds.length === 0) {
    return (
      <div className="bg-cardBg2 border border-aqua/30 rounded-2xl p-4 space-y-2">
        <p className="text-text font-bold text-sm">⇄ إنشاء النصف الثاني</p>
        <p className="text-hint text-[11px] leading-relaxed">
          لا توجد جولات بأرقام في هذه البطولة بعد. أضِف رقم الجولة لمباريات الذهاب أولاً،
          ثم أعِد المحاولة لإنشاء الإياب تلقائيًا.
        </p>
      </div>
    );
  }

  return (
    <div className="bg-cardBg2 border border-aqua/30 rounded-2xl p-4 space-y-3">
      <p className="text-text font-bold text-sm">⇄ إنشاء النصف الثاني (الإياب)</p>
      <p className="text-hint text-[11px] leading-relaxed">
        لكل جولة ذهاب، يُنشئ النظام جولة إياب بنفس المباريات مع عكس المضيف والضيف.
        حدِّد رقم الجولة الجديدة وتاريخها ووقتها. يُملأ الملعب تلقائيًا بملعب الفريق المضيف الجديد
        (من «ملاعب الفرق» أدناه، ويبقى فارغًا إن لم يُحدَّد)، والحالة «مجدولة»،
        ولا تتغيّر مباريات الذهاب. المباريات المُنشأة مسبقًا تُتخطّى تلقائيًا.
      </p>
      {scopeLabel && (
        <p className="text-aqua text-[11px] bg-aqua/10 border border-aqua/30 rounded-lg px-3 py-2">
          النطاق: {scopeLabel} فقط — الجولات والفرق أدناه تخصّها.
        </p>
      )}
      {hasGroups && !groupSelected && (
        <p className="text-gold text-[11px] bg-gold/10 border border-gold/30 rounded-lg px-3 py-2 leading-relaxed">
          ⚠️ هذه البطولة مقسّمة لمجموعات. اختر مجموعة من الفلاتر أعلاه ليقتصر الإنشاء عليها؛
          وإلا ستُدمج جولات كل المجموعات وتظهر فرقها جميعًا.
        </p>
      )}
      {noWeekCount > 0 && (
        <p className="text-gold text-[11px] bg-gold/10 border border-gold/30 rounded-lg px-3 py-2 leading-relaxed">
          ⚠️ {noWeekCount} مباراة بدون رقم جولة لن تُعكَس — أضِف لها رقم الجولة أولاً إن أردت تضمينها.
        </p>
      )}

      {/* Team grounds — the venue filled on each team's home matches. */}
      {teamsInComp.length > 0 && (
        <div className="rounded-xl border border-bdr bg-darkBg/40">
          <button onClick={() => setVenuesOpen(o => !o)}
            className="w-full flex items-center justify-between px-3 py-2 text-teal text-xs font-bold">
            <span>🏟️ ملاعب الفرق</span>
            <span className="text-hint text-[11px] font-normal">{venuesFilled}/{teamsInComp.length} · {venuesOpen ? 'إخفاء' : 'عرض'}</span>
          </button>
          {venuesOpen && (
            <div className="px-3 pb-3 space-y-1.5">
              {teamsInComp.map(t => (
                <div key={t.id} className="grid grid-cols-[1fr_1.5fr] gap-2 items-center">
                  <span className="text-text text-xs truncate">{t.name}</span>
                  <input value={teamVenues[t.id] ?? ''}
                    onChange={e => setTeamVenues(prev => ({ ...prev, [t.id]: e.target.value }))}
                    list={VENUES_LIST_ID} placeholder="ملعب المضيف (اختياري)" className={inputCls} />
                </div>
              ))}
              <VenuesDatalist venues={venues} />
            </div>
          )}
        </div>
      )}

      <div className="space-y-2">
        {/* Header row */}
        <div className="grid grid-cols-[1fr_auto_auto_auto] gap-2 items-center text-hint text-[10px] font-bold px-1">
          <span>جولة الذهاب</span>
          <span className="w-16 text-center">الجولة الجديدة</span>
          <span className="w-[8.5rem] text-center">التاريخ</span>
          <span className="w-20 text-center">الوقت</span>
        </div>
        {rounds.map(r => {
          const cfg = rows[r.week];
          if (!cfg) return null;
          return (
            <div key={r.week}
              className={`grid grid-cols-[1fr_auto_auto_auto] gap-2 items-center rounded-lg border px-2 py-1.5 ${
                cfg.include ? 'border-bdr bg-darkBg/40' : 'border-bdr/40 opacity-50'
              }`}>
              <label className="flex items-center gap-2 text-text text-xs cursor-pointer min-w-0">
                <input type="checkbox" checked={cfg.include}
                  onChange={e => setRow(r.week, { include: e.target.checked })} />
                <span className="truncate">الجولة {r.week}
                  <span className="text-hint"> · {r.matches.length} مباراة</span>
                </span>
              </label>
              <input value={cfg.newWeek} disabled={!cfg.include}
                onChange={e => setRow(r.week, { newWeek: e.target.value })}
                placeholder="#" dir="ltr"
                className={inputCls + ' w-16 text-center' + (cfg.include ? '' : ' opacity-40')} />
              <input type="date" value={cfg.date} disabled={!cfg.include}
                onChange={e => setRow(r.week, { date: e.target.value })}
                className={inputCls + ' w-[8.5rem]' + (cfg.include ? '' : ' opacity-40')} />
              <input type="time" value={cfg.time} disabled={!cfg.include}
                onChange={e => setRow(r.week, { time: e.target.value })}
                className={inputCls + ' w-20' + (cfg.include ? '' : ' opacity-40')} />
            </div>
          );
        })}
      </div>

      {err && <p className="text-loss text-xs">{err}</p>}
      {result && <p className="text-win text-[11px] bg-win/10 border border-win/30 rounded-lg px-3 py-2">{result}</p>}

      <div className="flex items-center gap-2">
        <button onClick={generate}
          disabled={busy || included.length === 0 || totalToCreate === 0}
          className="flex-1 bg-aqua text-on-accent font-extrabold py-2.5 rounded-xl disabled:opacity-50">
          {busy
            ? `جارٍ الإنشاء… ${progress?.done ?? 0}/${progress?.total ?? 0}`
            : `إنشاء ${totalToCreate} مباراة في ${included.length} جولة`}
        </button>
        <button onClick={onClose} disabled={busy}
          className="text-hint text-xs font-bold px-4 py-2.5 border border-bdr rounded-xl disabled:opacity-50">
          إغلاق
        </button>
      </div>
    </div>
  );
}

function MatchEditor({ token, match, teams, stages, venues, onVenueSaved, canEdit, onChange, onBack }: {
  token: string; match: EntryMatch; teams: EntryTeam[]; stages: MStage[];
  venues: string[]; onVenueSaved: () => void; canEdit: boolean;
  onChange: (m: EntryMatch) => void; onBack: () => void;
}) {
  const [players, setPlayers] = useState<Record<number, EntryPlayer[]>>({});
  const [hs, setHs] = useState(match.home_score ?? '');
  const [as, setAs] = useState(match.away_score ?? '');
  const [hp, setHp] = useState<string | number>(match.home_penalty_score ?? '');
  const [ap, setAp] = useState<string | number>(match.away_penalty_score ?? '');
  const [status, setStatus] = useState(match.status);
  const [mDate, setMDate] = useState(match.date);
  const [mTime, setMTime] = useState(match.time);
  const [week, setWeek] = useState(match.week || '');
  const [weekSaved, setWeekSaved] = useState(false);
  const [venue, setVenue] = useState(match.venue || '');
  const [venueSaved, setVenueSaved] = useState(false);
  const [note, setNote] = useState(match.note || '');
  const [noteSaved, setNoteSaved] = useState(false);
  const [stageId, setStageId] = useState(match.stage_id ? String(match.stage_id) : '');
  const [groupId, setGroupId] = useState(match.group_id ? String(match.group_id) : '');
  const [stageSaved, setStageSaved] = useState(false);
  const [confirmDel, setConfirmDel] = useState(false);
  const [delBusy, setDelBusy] = useState(false);
  const [softDeleted, setSoftDeleted] = useState(false);
  const [schedSaved, setSchedSaved] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [editGoalId, setEditGoalId] = useState<number | null>(null);
  const [editCardId, setEditCardId] = useState<number | null>(null);
  const [editSubId, setEditSubId] = useState<number | null>(null);
  const [editKickId, setEditKickId] = useState<number | null>(null);
  const [editMissId, setEditMissId] = useState<number | null>(null);
  const missed = match.missed_penalties ?? [];

  const editorStage = stages.find(s => s.id === Number(stageId));
  const editorGroups = editorStage?.groups ?? [];

  // Teams may only be corrected while nothing is tied to a specific side yet:
  // goals, cards, subs, shootout kicks and line-up rows all carry a team_id.
  const matchHasEvents =
    match.goals.length > 0 || match.cards.length > 0 || match.subs.length > 0 ||
    (match.shootout?.length ?? 0) > 0 || missed.length > 0 ||
    sideCount(match.lineup.home) + sideCount(match.lineup.away) > 0;

  const saveStage = async () => {
    setErr(null);
    const selectedGroup = editorGroups.find(g => g.id === Number(groupId));
    try {
      const m = await apiUpdateMatch(token, match.id, {
        stage_id: stageId ? Number(stageId) : null,
        group_id: groupId ? Number(groupId) : null,
        round: selectedGroup ? (selectedGroup.name_ar || selectedGroup.name_en || '') : undefined,
      });
      onChange(m); setStageSaved(true); setTimeout(() => setStageSaved(false), 1500);
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
  };

  useEffect(() => {
    [match.home.id, match.away.id].forEach(id =>
      apiTeamPlayers(token, id).then(ps => setPlayers(p => ({ ...p, [id]: ps }))).catch(() => {}));
  }, [token, match.home.id, match.away.id]);

  // Every save returns the whole match, possibly with another admin's changes.
  // Take the new value wherever this form wasn't touched; keep what was typed.
  // Without this, the untouched old value would look like an edit next time.
  const lastMatch = useRef(match);
  useEffect(() => {
    const was = lastMatch.current;
    if (was === match) return;
    lastMatch.current = match;
    const text = (pick: (m: EntryMatch) => string | number | null | undefined) =>
      <T extends string | number>(cur: T): T =>
        (String(cur) === String(pick(was) ?? '') ? (pick(match) ?? '') as T : cur);
    setHs(text(m => m.home_score)); setAs(text(m => m.away_score));
    setHp(text(m => m.home_penalty_score)); setAp(text(m => m.away_penalty_score));
    setStatus(text(m => m.status));
    setMDate(text(m => m.date)); setMTime(text(m => m.time));
    setWeek(text(m => m.week)); setVenue(text(m => m.venue)); setNote(text(m => m.note));
    const idText = (pick: (m: EntryMatch) => number | null) => (cur: string) =>
      cur === String(pick(was) ?? '') ? String(pick(match) ?? '') : cur;
    setStageId(idText(m => m.stage_id)); setGroupId(idText(m => m.group_id));
  }, [match]);

  // Only what changed is sent, so saving the status from an editor opened earlier
  // can't put back an old score. The two scores go together: half of one
  // admin's result mixed with half of another's would be wrong for both.
  const [askStatus, setAskStatus] = useState(false);
  const saveScore = async (as_?: string) => {
    setErr(null);
    const num = (v: string | number) => (v === '' ? null : Number(v));
    const body: Record<string, unknown> = {};
    if (num(hs) !== match.home_score || num(as) !== match.away_score) {
      body.home_score = num(hs); body.away_score = num(as);
    }
    if (num(hp) !== match.home_penalty_score || num(ap) !== match.away_penalty_score) {
      body.home_penalty_score = num(hp); body.away_penalty_score = num(ap);
    }
    const newStatus = as_ ?? status;
    if (newStatus !== match.status) body.status = newStatus;
    // A scheduled match's score counts nowhere, and that is usually an oversight.
    if (!as_ && newStatus === 'scheduled' && num(hs) !== null && num(as) !== null
        && ('home_score' in body || 'status' in body)) {
      setAskStatus(true);
      return;
    }
    setAskStatus(false);
    if (as_) setStatus(as_);
    try {
      const m = await apiUpdateMatch(token, match.id, body);
      onChange(m); setSaved(true); setTimeout(() => setSaved(false), 1500);
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
  };

  // Schedule (or reschedule) the fixture, or clear its date back to TBD.
  const saveSchedule = async (clear: boolean) => {
    setErr(null);
    try {
      const m = await apiUpdateMatch(token, match.id, clear ? { date: '' } : { date: mDate, time: mTime });
      onChange(m); setMDate(m.date); setMTime(m.time);
      setSchedSaved(true); setTimeout(() => setSchedSaved(false), 1500);
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
  };

  // Round number (الجولة).
  const saveWeek = async () => {
    setErr(null);
    try {
      const m = await apiUpdateMatch(token, match.id, { week });
      onChange(m); setWeek(m.week || '');
      setWeekSaved(true); setTimeout(() => setWeekSaved(false), 1500);
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
  };

  // Ground the match is played on (الملعب).
  const saveVenue = async () => {
    setErr(null);
    try {
      const m = await apiUpdateMatch(token, match.id, { venue });
      onChange(m); setVenue(m.venue || ''); onVenueSaved();
      setVenueSaved(true); setTimeout(() => setVenueSaved(false), 1500);
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
  };

  // Free-text reason for the result (no-show, no ambulance, ground busy…).
  const saveNote = async () => {
    setErr(null);
    try {
      const m = await apiUpdateMatch(token, match.id, { note });
      onChange(m); setNote(m.note || '');
      setNoteSaved(true); setTimeout(() => setNoteSaved(false), 1500);
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
  };

  const deleteMatch = async () => {
    setErr(null); setDelBusy(true);
    try {
      await apiDeleteMatch(token, match.id);
      setSoftDeleted(true); setConfirmDel(false);
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
    finally { setDelBusy(false); }
  };

  const undoDelete = async () => {
    setErr(null); setDelBusy(true);
    try {
      const restored = await apiRestoreMatch(token, match.id);
      onChange(restored); setSoftDeleted(false);
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
    finally { setDelBusy(false); }
  };

  return (
    <div className="space-y-4">
      <button onClick={onBack} className="text-aqua text-sm font-bold">‹ رجوع للمباريات</button>

      {/* Score card */}
      <div className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-2xl p-4">
        <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2 text-center">
          <div className="text-sm font-bold">{teamLabel(match.home)}</div>
          <div className="flex items-center gap-2">
            <input type="number" min="0" value={hs} onChange={e => setHs(nonNegScore(e.target.value))} className="w-12 bg-darkBg border border-bdr rounded-lg px-1 py-2 text-center text-aqua font-extrabold text-lg tnum outline-none focus:border-aqua" />
            <span className="text-hint">-</span>
            <input type="number" min="0" value={as} onChange={e => setAs(nonNegScore(e.target.value))} className="w-12 bg-darkBg border border-bdr rounded-lg px-1 py-2 text-center text-aqua font-extrabold text-lg tnum outline-none focus:border-aqua" />
          </div>
          <div className="text-sm font-bold">{teamLabel(match.away)}</div>
        </div>
        {/* Penalty shootout score — shown when the match ends level */}
        {(hs !== '' && as !== '' && Number(hs) === Number(as)) || hp !== '' || ap !== '' ? (
          <div className="mt-3 pt-3 border-t border-bdr/50">
            <p className="text-hint text-[11px] mb-2">ركلات الترجيح (اختياري)</p>
            <div className="flex items-center justify-center gap-3">
              <input type="number" min="0" value={hp} onChange={e => setHp(nonNegScore(e.target.value))}
                placeholder="—" className="w-12 bg-darkBg border border-gold/40 rounded-lg px-1 py-2 text-center text-gold font-extrabold text-lg tnum outline-none focus:border-gold" />
              <span className="text-hint text-sm">ر.ت</span>
              <input type="number" min="0" value={ap} onChange={e => setAp(nonNegScore(e.target.value))}
                placeholder="—" className="w-12 bg-darkBg border border-gold/40 rounded-lg px-1 py-2 text-center text-gold font-extrabold text-lg tnum outline-none focus:border-gold" />
              {(hp !== '' || ap !== '') && (
                <button onClick={() => { setHp(''); setAp(''); }}
                  className="text-loss text-[11px] font-bold border border-loss/40 rounded px-2 py-1">مسح</button>
              )}
            </div>
          </div>
        ) : null}
        <div className="flex items-center gap-2 mt-3">
          <select value={status} onChange={e => setStatus(e.target.value)} className={inputCls + ' flex-1'}>
            {STATUS.map(s => <option key={s.v} value={s.v}>{s.l}</option>)}
          </select>
          <button onClick={() => saveScore()} className="bg-aqua text-on-accent font-extrabold px-5 py-2 rounded-lg text-sm">
            {saved ? '✓ حُفظ' : 'حفظ'}
          </button>
        </div>
        {askStatus && (
          <div className="mt-2 bg-gold/10 border border-gold/30 rounded-lg px-3 py-2 space-y-2">
            <p className="text-gold text-xs">⚠️ أدخلت نتيجة والمباراة ما زالت «مجدولة»، فلن تُحتسب في الترتيب ولن تظهر كنتيجة. هل انتهت المباراة؟</p>
            <div className="flex flex-wrap items-center gap-2">
              <button onClick={() => saveScore('completed')} className="bg-aqua text-on-accent font-bold px-3 py-1.5 rounded-lg text-xs">نعم، انتهت</button>
              <button onClick={() => saveScore('scheduled')} className="text-gold border border-gold/40 font-bold px-3 py-1.5 rounded-lg text-xs">احفظها مجدولة</button>
              <button onClick={() => setAskStatus(false)} className="text-hint text-xs font-bold px-2 py-1.5">إلغاء</button>
            </div>
          </div>
        )}
        {err && <p className="text-loss text-xs mt-2">{err}</p>}
        {/* Moment of the match — set it, change it, or clear it back to TBD. */}
        <div className="mt-3 pt-3 border-t border-bdr/50 flex items-end gap-2">
          {field('التاريخ', <input type="date" value={mDate} onChange={e => setMDate(e.target.value)} className={inputCls} />)}
          <div className="w-24">{field('الوقت', <input type="time" value={mTime} onChange={e => setMTime(e.target.value)} className={inputCls} />)}</div>
          <button onClick={() => saveSchedule(false)} disabled={!mDate}
            className="bg-aqua text-on-accent font-bold px-3 py-2 rounded-lg text-xs whitespace-nowrap disabled:opacity-40">
            {schedSaved ? '✓ حُفظ' : 'حفظ الموعد'}
          </button>
        </div>
        <div className="flex items-center gap-2 mt-2">
          <span className="flex-1 text-hint text-[10px]">الجولة {match.week || '—'} · {match.date || 'غير محدد'}</span>
          {match.date && (
            <button onClick={() => saveSchedule(true)}
              className="text-loss text-[10px] font-bold border border-loss/40 rounded px-2 py-1 whitespace-nowrap">
              جعله غير محدد
            </button>
          )}
        </div>
        {/* Round number (الجولة) — editable after the match is created. */}
        <div className="mt-3 pt-3 border-t border-bdr/50 flex items-end gap-2">
          <div className="w-28">{field('الجولة', <input value={week} onChange={e => setWeek(e.target.value)} placeholder="27" className={inputCls} />)}</div>
          <button onClick={saveWeek}
            className="bg-aqua text-on-accent font-bold px-3 py-2 rounded-lg text-xs whitespace-nowrap">
            {weekSaved ? '✓ حُفظ' : 'حفظ الجولة'}
          </button>
        </div>
        {/* Venue (الملعب). */}
        <div className="mt-3 flex items-end gap-2">
          <div className="flex-1">{field('الملعب', <input value={venue} onChange={e => setVenue(e.target.value)} list={VENUES_LIST_ID} placeholder="اسم الملعب" className={inputCls} />)}</div>
          <button onClick={saveVenue}
            className="bg-aqua text-on-accent font-bold px-3 py-2 rounded-lg text-xs whitespace-nowrap">
            {venueSaved ? '✓ حُفظ' : 'حفظ الملعب'}
          </button>
        </div>
        <VenuesDatalist venues={venues} />
      </div>

      {/* Teams — correct a fixture entered with the wrong side. */}
      <div className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-2xl p-4 space-y-3">
        <p className="text-text font-bold text-sm">🔁 الفريقان</p>
        {matchHasEvents ? (
          <p className="text-hint text-[11px] leading-relaxed">
            لتغيير الفريقين، احذف أولاً الأهداف والبطاقات والتبديلات والتشكيلة المسجّلة لهذه المباراة
            (أو احذف المباراة وأنشئها من جديد) — فالفريقان مرتبطان بهذه الأحداث.
          </p>
        ) : (
          <TeamsEditor token={token} match={match} teams={teams} onChange={onChange} />
        )}
      </div>

      {/* Stage / Group assignment */}
      {stages.length > 0 && (
        <div className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-2xl p-4 space-y-3">
          <p className="text-text font-bold text-sm">📋 الدور والمجموعة</p>
          <div className="grid grid-cols-2 gap-2">
            {field('الدور', (
              <select value={stageId} onChange={e => { setStageId(e.target.value); setGroupId(''); }} className={inputCls}>
                <option value="">— بدون دور</option>
                {stages.map(s => <option key={s.id} value={s.id}>{s.name_ar || s.name_en || s.type}</option>)}
              </select>
            ))}
            {editorGroups.length > 0 && field('المجموعة', (
              <select value={groupId} onChange={e => setGroupId(e.target.value)} className={inputCls}>
                <option value="">— بدون مجموعة</option>
                {editorGroups.map(g => <option key={g.id} value={g.id}>{g.name_ar || g.name_en || `Group ${g.id}`}</option>)}
              </select>
            ))}
          </div>
          <button onClick={saveStage} className="bg-aqua text-on-accent font-bold px-4 py-2 rounded-lg text-xs">
            {stageSaved ? '✓ حُفظ' : 'حفظ الدور / المجموعة'}
          </button>
        </div>
      )}

      {/* Match note — a free-text reason for the result. */}
      <div className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-2xl p-4 space-y-2">
        <p className="text-text font-bold text-sm">📝 ملاحظة المباراة</p>
        <p className="text-hint text-[11px] leading-relaxed">
          سبب النتيجة إن وُجد — مثل عدم حضور أحد الفريقين، عدم وجود سيارة إسعاف، أو انشغال الملعب بمباراة أخرى.
        </p>
        <textarea value={note} onChange={e => setNote(e.target.value)} rows={2} maxLength={255}
          placeholder="اكتب الملاحظة هنا…" className={inputCls + ' resize-none'} />
        <div className="flex items-center justify-between">
          <span className="text-hint text-[10px] tnum">{note.length}/255</span>
          <button onClick={saveNote}
            className="bg-aqua text-on-accent font-bold px-4 py-1.5 rounded-lg text-sm">
            {noteSaved ? '✓ حُفظ' : 'حفظ الملاحظة'}
          </button>
        </div>
      </div>

      {/* Goals */}
      <EventSection title="⚽ الأهداف" items={match.goals.map(g => ({
        id: g.id, side: g.side, main: g.scorer, sub: [g.assist && `صناعة ${g.assist}`, g.is_penalty && 'ركلة جزاء', g.is_own_goal && 'عكسية'].filter(Boolean).join(' · '), minute: g.minute,
      }))} onDelete={async id => { setEditGoalId(null); onChange(await apiDeleteGoal(token, id)); }}
        onEdit={setEditGoalId} editingId={editGoalId}
        home={match.home.name} away={match.away.name}
        form={<GoalForm token={token} match={match} players={players}
          editGoal={match.goals.find(g => g.id === editGoalId) ?? null}
          onCancelEdit={() => setEditGoalId(null)}
          onAdd={m => { onChange(m); setEditGoalId(null); }} />} />

      {/* Penalties in play that did not go in. A scored one is a goal ticked
          «ركلة جزاء» above; shootout kicks are separate, below. */}
      <EventSection title="❌ ضربات جزاء ضائعة" items={missed.map(p => ({
        id: p.id, side: p.side, main: p.player,
        sub: p.outcome === 'saved' ? (p.keeper ? `تصدّى لها ${p.keeper}` : 'تصدّى لها الحارس') : 'خارج المرمى / القائم',
        minute: p.minute,
      }))} onDelete={async id => { setEditMissId(null); onChange(await apiDeleteMissedPen(token, id)); }}
        onEdit={setEditMissId} editingId={editMissId}
        home={match.home.name} away={match.away.name}
        form={<MissedPenForm token={token} match={match} players={players}
          editMiss={missed.find(p => p.id === editMissId) ?? null}
          onCancelEdit={() => setEditMissId(null)}
          onAdd={m => { onChange(m); setEditMissId(null); }} />} />

      {/* Penalty shootout kicks — only shown for draws with a penalty score set */}
      {(match.home_penalty_score != null || match.away_penalty_score != null || (match.shootout?.length ?? 0) > 0) && (
        <EventSection title="🥅 ركلات الترجيح"
          items={(match.shootout ?? []).map(k => ({
            id: k.id, side: k.side,
            main: k.player || '—',
            sub: k.result === 'scored' ? '✓ سجّل' : k.result === 'missed' ? '✗ أخطأ' : k.result === 'saved' ? '🧤 أوقفه الحارس' : '↗ خارج',
            minute: null,
          }))}
          onDelete={async id => { setEditKickId(null); onChange(await apiDeleteShootoutKick(token, id)); }}
          onEdit={setEditKickId} editingId={editKickId}
          home={match.home.name} away={match.away.name}
          form={<ShootoutKickForm token={token} match={match}
            editKick={(match.shootout ?? []).find(k => k.id === editKickId) ?? null}
            onCancelEdit={() => setEditKickId(null)}
            onAdd={m => { onChange(m); setEditKickId(null); }} />} />
      )}

      {/* Cards */}
      <EventSection title="🟨 البطاقات" items={match.cards.map(c => ({
        id: c.id, side: c.side, main: c.player, sub: c.card_type === 'red' ? 'حمراء' : c.card_type === 'second_yellow' ? 'صفراء ثانية' : 'صفراء', minute: c.minute,
      }))} onDelete={async id => { setEditCardId(null); onChange(await apiDeleteCard(token, id)); }}
        onEdit={setEditCardId} editingId={editCardId}
        home={match.home.name} away={match.away.name}
        form={<CardForm token={token} match={match} players={players}
          editCard={match.cards.find(c => c.id === editCardId) ?? null}
          onCancelEdit={() => setEditCardId(null)}
          onAdd={m => { onChange(m); setEditCardId(null); }} />} />

      {/* Line-up — above substitutions, since the squad has to exist first. */}
      <LineupSection key={`${match.home.id}-${match.away.id}`} token={token} match={match} players={players} canEdit={canEdit} onChange={onChange} />

      {/* Substitutions */}
      <EventSection title="🔁 التبديلات" items={match.subs.map(s => ({
        id: s.id, side: s.side, main: `↑ ${s.player_in}`, sub: `↓ ${s.player_out}`, minute: s.minute,
      }))} onDelete={async id => { setEditSubId(null); onChange(await apiDeleteSub(token, id)); }}
        onEdit={setEditSubId} editingId={editSubId}
        home={match.home.name} away={match.away.name}
        form={<SubForm token={token} match={match}
          editSub={match.subs.find(s => s.id === editSubId) ?? null}
          onCancelEdit={() => setEditSubId(null)}
          onAdd={m => { onChange(m); setEditSubId(null); }} />} />

      {/* Delete / undo-delete — editor-only; the backend rejects a clerk's
          delete with 403, so a clerk (data entry) doesn't see it at all. */}
      {canEdit && (softDeleted ? (
        <div className="bg-cardBg border border-gold/30 rounded-2xl p-4 space-y-2">
          <p className="text-gold font-bold text-sm">تم حذف المباراة</p>
          <p className="text-hint text-[11px] leading-relaxed">
            المباراة مخفية الآن من الجمهور. يمكن استردادها خلال 24 ساعة.
          </p>
          {err && <p className="text-loss text-xs">{err}</p>}
          <div className="flex gap-2">
            <button onClick={undoDelete} disabled={delBusy}
              className="bg-gold text-black font-bold px-4 py-2 rounded-lg text-sm disabled:opacity-50">
              {delBusy ? '…' : 'تراجع عن الحذف'}
            </button>
            <button onClick={onBack} className="text-hint text-sm font-bold px-4 py-2 border border-bdr rounded-lg">
              العودة
            </button>
          </div>
        </div>
      ) : (
        <div className="bg-cardBg border border-loss/30 rounded-2xl p-4 space-y-2">
          <p className="text-text font-bold text-sm">حذف المباراة</p>
          <p className="text-hint text-[11px] leading-relaxed">
            تختفي المباراة فورًا من الجمهور والترتيب، ويمكن استردادها من قائمة المباريات خلال 24 ساعة.
          </p>
          {!confirmDel ? (
            <button onClick={() => setConfirmDel(true)}
              className="text-loss text-sm font-bold border border-loss/40 rounded-lg px-4 py-2">
              🗑️ حذف المباراة
            </button>
          ) : (
            <div className="flex items-center gap-2">
              <span className="flex-1 text-loss text-xs">هل أنت متأكد؟</span>
              <button onClick={() => setConfirmDel(false)} className="text-hint text-xs font-bold px-3 py-2">إلغاء</button>
              <button onClick={deleteMatch} disabled={delBusy}
                className="bg-loss text-white font-bold px-4 py-2 rounded-lg text-sm disabled:opacity-50">
                {delBusy ? '…' : 'تأكيد الحذف'}
              </button>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

// ── Round-results notification ───────────────────────────────────────────────
// After a round's results are entered, send ONE digest push to the competition's
// followers (a round at a time is how entry works), instead of one per match.
// Editors+ only; runs in dry-run until Firebase credentials are configured.
function RoundNotify({ token, cid, matches }: {
  token: string; cid: number; matches: EntryMatchRow[];
}) {
  const [week, setWeek] = useState('');
  const [group, setGroup] = useState('');   // '' = the whole round (all groups)
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  // Each stage numbers its rounds from 1, so with several the admin says which.
  const [stage, setStage] = useState('');
  const stageOptions = useMemo(() => {
    const seen = new Map<number, string>();
    for (const m of matches) {
      if (m.stage_id != null && !seen.has(m.stage_id)) seen.set(m.stage_id, m.stage_name || `#${m.stage_id}`);
    }
    return [...seen.entries()].map(([id, name]) => ({ id, name })).sort((a, b) => a.id - b.id);
  }, [matches]);
  const needsStage = stageOptions.length > 1;
  const inStage = useMemo(
    () => (needsStage ? matches.filter(m => String(m.stage_id) === stage) : matches),
    [matches, needsStage, stage]);

  const weeks = useMemo(() => {
    const seen = [...new Set(inStage.map(m => m.week).filter(Boolean))];
    return seen.sort((a, b) => (Number(a) || 0) - (Number(b) || 0) || a.localeCompare(b));
  }, [inStage]);

  // Groups that have matches — the digest can be scoped to one, so a grouped
  // competition can send a group's round without waiting for the others. Hidden
  // for a flat competition.
  const groups = useMemo(() => {
    const seen = new Map<number, string>();
    for (const m of inStage) {
      if (m.group_id != null && !seen.has(m.group_id))
        seen.set(m.group_id, m.group_name || `#${m.group_id}`);
    }
    return [...seen.entries()].map(([id, name]) => ({ id, name }))
      .sort((a, b) => a.name.localeCompare(b.name, 'ar'));
  }, [inStage]);

  const inWeek = useMemo(
    () => inStage.filter(m => m.week === week && (!group || String(m.group_id) === group)),
    [inStage, week, group]);
  const done = inWeek.filter(m =>
    m.status === 'completed' && m.home_score != null && m.away_score != null).length;
  const total = inWeek.length;
  const allDone = total > 0 && done === total;

  const send = async () => {
    setErr(null); setMsg(null); setBusy(true);
    try {
      const r = await apiNotifyRound(token, cid, week, group ? Number(group) : undefined, needsStage ? Number(stage) : undefined);
      const dry = r.notification?.status === 'dry_run';
      setMsg(dry
        ? `✓ جُهّز الإشعار (وضع التجربة) — ${r.count} مباراة. يُرسل فعليًا بعد ربط Firebase.`
        : `✓ أُرسل الإشعار — ${r.count} مباراة.`);
      setConfirm(false);
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
    finally { setBusy(false); }
  };

  return (
    <div className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-2xl p-4 space-y-3">
      <p className="text-text font-bold text-sm">🔔 إشعار نتائج الجولة</p>
      <p className="text-hint text-[11px] leading-relaxed">
        بعد إدخال نتائج الجولة، أرسِل إشعارًا واحدًا لمتابعي هذه البطولة — بدل إشعار لكل مباراة.
      </p>
      {needsStage && (
        <select value={stage} onChange={e => { setStage(e.target.value); setWeek(''); setGroup(''); setMsg(null); setConfirm(false); }} className={inputCls}>
          <option value="">— اختر الدور —</option>
          {stageOptions.map(s => <option key={s.id} value={String(s.id)}>{s.name}</option>)}
        </select>
      )}
      <select value={week} disabled={needsStage && !stage} onChange={e => { setWeek(e.target.value); setMsg(null); setConfirm(false); }} className={inputCls}>
        <option value="">— اختر الجولة —</option>
        {weeks.map(w => <option key={w} value={w}>الجولة {w}</option>)}
      </select>
      {groups.length > 0 && (
        <select value={group} onChange={e => { setGroup(e.target.value); setMsg(null); setConfirm(false); }} className={inputCls}>
          <option value="">كل المجموعات</option>
          {groups.map(g => <option key={g.id} value={String(g.id)}>{g.name}</option>)}
        </select>
      )}
      {week && (
        <p className={`text-[11px] font-bold ${allDone ? 'text-win' : 'text-gold'}`}>
          {allDone ? '✅' : '⏳'} {done}/{total} مباراة لها نتيجة
        </p>
      )}
      {err && <p className="text-loss text-xs">{err}</p>}
      {msg && <p className="text-win text-[11px] bg-win/10 border border-win/30 rounded-lg px-3 py-2">{msg}</p>}
      {!confirm ? (
        <button onClick={() => setConfirm(true)} disabled={!week || done === 0}
          className="w-full bg-aqua text-on-accent font-extrabold py-2.5 rounded-xl disabled:opacity-50">
          🔔 أرسل إشعار نتائج الجولة
        </button>
      ) : (
        <div className="flex items-center gap-2">
          <span className="flex-1 text-teal text-xs">إرسال إشعار بـ{done} نتيجة لمتابعي البطولة؟</span>
          <button onClick={() => setConfirm(false)} className="text-hint text-xs font-bold px-3 py-2">إلغاء</button>
          <button onClick={send} disabled={busy}
            className="bg-aqua text-on-accent font-bold px-4 py-2 rounded-lg text-sm disabled:opacity-50">
            {busy ? '…' : 'تأكيد الإرسال'}
          </button>
        </div>
      )}
    </div>
  );
}

// ── Teams (correction) ───────────────────────────────────────────────────────
// Fix a match saved with the wrong side. Only rendered while the match has no
// team-bound events; the backend enforces the same rule.
function TeamsEditor({ token, match, teams, onChange }: {
  token: string; match: EntryMatch; teams: EntryTeam[]; onChange: (m: EntryMatch) => void;
}) {
  const [home, setHome] = useState(String(match.home.id));
  const [away, setAway] = useState(String(match.away.id));
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  // Follow the server's teams if they change under us (e.g. after a save).
  useEffect(() => {
    setHome(String(match.home.id)); setAway(String(match.away.id));
  }, [match.home.id, match.away.id]);

  const dirty = home !== String(match.home.id) || away !== String(match.away.id);

  const save = async () => {
    if (home === away) { setErr('اختر فريقين مختلفين'); return; }
    setErr(null); setBusy(true);
    try {
      const m = await apiUpdateMatch(token, match.id, { home_team_id: Number(home), away_team_id: Number(away) });
      onChange(m); setSaved(true); setTimeout(() => setSaved(false), 1500);
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
    finally { setBusy(false); }
  };

  const opts = teams.map(t => <option key={t.id} value={t.id}>{teamLabel(t)}</option>);
  return (
    <div className="space-y-2">
      <div className="grid grid-cols-2 gap-2">
        {field('المضيف', <select value={home} onChange={e => setHome(e.target.value)} className={inputCls}>{opts}</select>)}
        {field('الضيف', <select value={away} onChange={e => setAway(e.target.value)} className={inputCls}>{opts}</select>)}
      </div>
      {err && <p className="text-loss text-xs">{err}</p>}
      <div className="flex items-center gap-2">
        <button onClick={() => { const h = home; setHome(away); setAway(h); }}
          className="text-teal text-xs font-bold border border-bdr rounded-lg px-3 py-1.5 hover:border-aqua/40">
          ⇄ تبديل المضيف والضيف
        </button>
        <button onClick={save} disabled={busy || !dirty || home === away}
          className="bg-aqua text-on-accent font-bold px-4 py-1.5 rounded-lg text-sm disabled:opacity-50">
          {saved ? '✓ حُفظ' : 'حفظ الفريقين'}
        </button>
      </div>
    </div>
  );
}

// ── Line-up ──────────────────────────────────────────────────────────────────
// One side at a time, saved whole: an XI is picked as a set, and sending it in
// one call means a save can never leave half a list behind. Only starter/bench
// is recorded — no minutes or positions.
type SquadDraft = Pick<EntrySide, 'starters' | 'subs' | 'called'>;

function LineupSection({ token, match, players, canEdit, onChange }: {
  token: string; match: EntryMatch; players: Record<number, EntryPlayer[]>;
  canEdit: boolean; onChange: (m: EntryMatch) => void;
}) {
  const [teamId, setTeamId] = useState(String(match.home.id));
  const side = Number(teamId) === match.home.id ? match.lineup.home : match.lineup.away;
  // Unsaved picks per team, so switching sides or saving something else on the
  // match (a goal, the score) doesn't throw them away. No entry = as saved.
  const [drafts, setDrafts] = useState<Record<string, SquadDraft>>({});
  const { starters, subs, called } = drafts[teamId] ?? side;
  const [extra, setExtra] = useState('');
  const [search, setSearch] = useState('');
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [newsBusy, setNewsBusy] = useState(false);
  const [newsMsg, setNewsMsg] = useState<string | null>(null);

  useEffect(() => { setErr(null); setSearch(''); }, [teamId]);

  // Registered players come back already ordered like a team sheet (by position,
  // then name); keep that order and map each name to its position for the label.
  const rosterPlayers = players[Number(teamId)] ?? [];
  const posOf = useMemo(() => new Map(rosterPlayers.map(p => [p.name, p.position])), [rosterPlayers]);
  // Anyone already named but not on the roster (created on the fly) is appended,
  // alphabetical, after the registered squad.
  const extras = [...new Set([...starters, ...subs, ...called])]
    .filter(n => !posOf.has(n)).sort((a, b) => a.localeCompare(b, 'ar'));
  const roster = [...rosterPlayers.map(p => p.name), ...extras];
  const inSquad = (n: string) => starters.includes(n) || subs.includes(n) || called.includes(n);
  // Filter the displayed list by the search box (toggles still act on the full
  // roster). Normalise alef/ya variants so "احمد"/"أحمد" and "يحيى"/"يحيي" match.
  const norm = (s: string) => s.replace(/[أإآ]/g, 'ا').replace(/ى/g, 'ي').replace(/ة/g, 'ه').trim();
  const q = norm(search);
  const shownRoster = q ? roster.filter(n => norm(n).includes(q)) : roster;

  // Move a player to exactly one role, or remove from the squad entirely (null).
  const place = (name: string, role: 'start' | 'sub' | 'called' | null) => {
    setDrafts(d => {
      const cur: SquadDraft = d[teamId] ?? side;
      const put = (list: string[], on: boolean) => {
        const w = list.filter(x => x !== name);
        return on ? [...w, name] : w;
      };
      return { ...d, [teamId]: {
        starters: put(cur.starters, role === 'start'),
        subs: put(cur.subs, role === 'sub'),
        called: put(cur.called, role === 'called'),
      } };
    });
  };
  // استدعاء: in/out of the squad. أساسي/بديل: set that role (auto-calls the player);
  // tapping the active role again drops back to just "called".
  const callToggle = (n: string) => place(n, inSquad(n) ? null : 'called');
  const starterToggle = (n: string) => place(n, starters.includes(n) ? 'called' : 'start');
  const subToggle = (n: string) => place(n, subs.includes(n) ? 'called' : 'sub');

  const addExtra = () => {
    const n = extra.trim();
    if (n && !inSquad(n)) place(n, 'called');
    setExtra('');
  };

  const key = (a: string[]) => a.join('|');
  const dirty = key(starters) !== key(side.starters) || key(subs) !== key(side.subs) || key(called) !== key(side.called);
  const squadTotal = starters.length + subs.length + called.length;
  const router = useRouter();

  // Build the draft server-side, stash it, and hand off to the news editor — the
  // admin adds a proper cover photo, reviews, and publishes it there. No auto-post.
  const makeNews = async () => {
    setNewsMsg(null); setNewsBusy(true);
    try {
      const d = await apiSquadNewsDraft(token, match.id, Number(teamId));
      sessionStorage.setItem('squadNewsDraft', JSON.stringify({ title_ar: d.title, details_ar: d.body, date: d.date }));
      router.push('/admin/content');
    } catch (e) { setNewsMsg(e instanceof Error ? e.message : 'خطأ'); setNewsBusy(false); }
  };

  const save = async () => {
    setErr(null); setBusy(true);
    const sent = drafts[teamId];
    try {
      onChange(await apiSetLineup(token, match.id, Number(teamId), starters, subs, called));
      // Back to showing the saved squad, unless it was changed again meanwhile.
      setDrafts(d => {
        if (d[teamId] !== sent) return d;
        const rest = { ...d };
        delete rest[teamId];
        return rest;
      });
    }
    catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
    finally { setBusy(false); }
  };

  const pill = (on: boolean, cls: string) =>
    `text-[11px] font-bold rounded-lg px-2.5 py-1 border ${on ? cls : 'text-hint border-bdr'}`;

  return (
    <div className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-2xl p-4 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-text font-bold text-sm">👥 القائمة المستدعاة</p>
        <span className="text-hint text-[11px] tnum">{squadTotal} مستدعى · {starters.length} أساسي · {subs.length} بديل</span>
      </div>
      <p className="text-hint text-[11px]">استدعِ اللاعبين، ثم حدّد الأساسي/البديل لاحقًا عند معرفتهم.</p>
      <SideSelect match={match} value={teamId} onChange={setTeamId} />

      {roster.length > 6 && (
        <div className="relative">
          <input value={search} onChange={e => setSearch(e.target.value)}
            placeholder="🔍 ابحث عن لاعب…" className={inputCls} />
          {search && (
            <button onClick={() => setSearch('')}
              className="absolute inset-y-0 left-2 text-hint text-sm px-1" aria-label="مسح البحث">✕</button>
          )}
        </div>
      )}

      <div className="space-y-1">
        {shownRoster.map(n => {
          const called_ = called.includes(n);
          const isStart = starters.includes(n);
          const isSub = subs.includes(n);
          const member = called_ || isStart || isSub;
          return (
            <div key={n} className="flex flex-col gap-1.5 bg-darkBg/60 border border-bdr rounded-lg px-3 py-1.5 sm:flex-row sm:items-center">
              <span className={`min-w-0 flex-1 text-sm break-words sm:truncate ${member ? 'text-text' : 'text-hint'}`}>
                {n}{posOf.get(n) && <span className="text-hint text-[11px]"> · {posOf.get(n)}</span>}
              </span>
              <div className="flex items-center gap-1.5 shrink-0">
                <button onClick={() => callToggle(n)}
                  className={pill(member, 'text-win border-win/50 bg-win/10')}>استدعاء</button>
                <button onClick={() => starterToggle(n)}
                  className={pill(isStart, 'text-aqua border-aqua/50 bg-aqua/10')}>أساسي</button>
                <button onClick={() => subToggle(n)}
                  className={pill(isSub, 'text-gold border-gold/50 bg-gold/10')}>بديل</button>
              </div>
            </div>
          );
        })}
        {roster.length === 0 && <p className="text-hint text-xs">لا توجد قائمة لهذا الفريق بعد</p>}
        {roster.length > 0 && shownRoster.length === 0 && (
          <p className="text-hint text-xs">لا يوجد لاعب مطابق لبحثك</p>
        )}
      </div>

      <div className="flex gap-2">
        <input value={extra} onChange={e => setExtra(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter') addExtra(); }}
          placeholder="أضف لاعبًا غير مسجّل…" className={inputCls} />
        <button onClick={addExtra} disabled={!extra.trim()}
          className="text-aqua text-xs font-bold px-3 border border-aqua/40 rounded-lg disabled:opacity-40 whitespace-nowrap">+ استدعاء</button>
      </div>

      {err && <p className="text-loss text-xs">{err}</p>}
      <button onClick={save} disabled={busy || !dirty}
        className="w-full bg-aqua text-on-accent font-extrabold py-2 rounded-lg text-sm disabled:opacity-40">
        {busy ? '…' : 'حفظ القائمة'}
      </button>

      {/* Prepare a squad-news draft and open the news editor (admin adds the
          cover photo, reviews, then publishes). Editorial + news-editor only, so
          a clerk (who can't reach أخبار and whom the backend would 403) is not
          shown it. */}
      {canEdit && <>
        <button onClick={makeNews} disabled={newsBusy || dirty || squadTotal === 0}
          className="w-full border border-gold/50 bg-gold/10 text-gold font-bold py-2 rounded-lg text-sm disabled:opacity-40">
          {newsBusy ? '…' : '📣 تجهيز خبر القائمة'}
        </button>
        <p className="text-hint text-[11px]">يفتح محرّر الأخبار بالعنوان والأسماء جاهزة — أضِف صورة الغلاف ثم انشر.</p>
        {dirty && squadTotal > 0 && <p className="text-hint text-[11px]">احفظ القائمة أولًا.</p>}
        {newsMsg && <p className="text-loss text-[11px]">{newsMsg}</p>}
      </>}
    </div>
  );
}

// ── Substitutions ────────────────────────────────────────────────────────────
function SubForm({ token, match, onAdd, editSub, onCancelEdit }: {
  token: string; match: EntryMatch; onAdd: (m: EntryMatch) => void;
  editSub?: EntrySub | null; onCancelEdit?: () => void;
}) {
  const [teamId, setTeamId] = useState(String(match.home.id));
  const [out, setOut] = useState(''); const [inn, setInn] = useState(''); const [minute, setMinute] = useState('');
  const [err, setErr] = useState<string | null>(null); const [busy, setBusy] = useState(false);

  // Pick from the named squad, so a typo cannot invent a player here.
  const side = Number(teamId) === match.home.id ? match.lineup.home : match.lineup.away;
  const named = sideNames(side);

  // Load the chosen sub in edit mode; blank the form otherwise.
  useEffect(() => {
    if (editSub) {
      setTeamId(String(editSub.team_id));
      setOut(editSub.player_out); setInn(editSub.player_in);
      setMinute(editSub.minute != null ? String(editSub.minute) : ''); setErr(null);
    } else { setOut(''); setInn(''); setMinute(''); setErr(null); }
  }, [editSub]);

  const submit = async () => {
    if (!out.trim() || !inn.trim()) return;
    setErr(null); setBusy(true);
    try {
      const body = { team_id: Number(teamId), player_out: out, player_in: inn, minute: minute || undefined };
      onAdd(editSub ? await apiUpdateSub(token, editSub.id, body) : await apiAddSub(token, match.id, body));
      if (!editSub) { setOut(''); setInn(''); setMinute(''); }
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
    finally { setBusy(false); }
  };

  return (
    <div className={`border-t pt-3 space-y-2 ${editSub ? 'border-aqua/40' : 'border-bdr/50'}`}>
      {editSub && <p className="text-aqua text-[11px] font-bold">✎ تعديل تبديل</p>}
      <datalist id={`sq-${teamId}`}>{named.map(n => <option key={n} value={n} />)}</datalist>
      <div className="grid grid-cols-2 gap-2">
        <SideSelect match={match} value={teamId} onChange={v => { setTeamId(v); setOut(''); setInn(''); }} />
        <input value={minute} onChange={e => setMinute(e.target.value)} type="number" placeholder="الدقيقة" className={inputCls} />
        <input value={out} onChange={e => setOut(e.target.value)} list={`sq-${teamId}`} placeholder="خارج ↓" className={inputCls} />
        <input value={inn} onChange={e => setInn(e.target.value)} list={`sq-${teamId}`} placeholder="داخل ↑" className={inputCls} />
      </div>
      {named.length === 0 && <p className="text-hint text-[11px]">احفظ تشكيلة هذا الفريق أولًا لاختيار الأسماء.</p>}
      {err && <p className="text-loss text-xs">{err}</p>}
      <div className="flex items-center gap-2">
        {editSub && <button onClick={onCancelEdit} className="text-hint text-xs font-bold px-2">إلغاء</button>}
        <button onClick={submit} disabled={busy || !out.trim() || !inn.trim()}
          className="flex-1 bg-gold/90 text-on-accent font-bold py-1.5 rounded-lg text-sm disabled:opacity-50">
          {editSub ? 'حفظ التعديل' : '+ إضافة تبديل'}</button>
      </div>
    </div>
  );
}

function EventSection({ title, items, onDelete, onEdit, editingId, home, away, form }: {
  title: string; items: { id: number; side: string; main: string; sub: string; minute: number | null }[];
  onDelete: (id: number) => void; onEdit?: (id: number) => void; editingId?: number | null;
  home: Loc; away: Loc; form: React.ReactNode;
}) {
  return (
    <div className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-2xl p-4 space-y-3">
      <p className="text-text font-bold text-sm">{title}</p>
      <div className="space-y-1.5">
        {items.map(it => (
          <div key={it.id} className={`flex items-center gap-2 border rounded-lg px-3 py-2 ${it.id === editingId ? 'bg-aqua/10 border-aqua/50' : 'bg-darkBg/60 border-bdr'}`}>
            <span className="text-[10px] text-hint w-10">{it.side === 'home' ? loc(home).slice(0, 6) : loc(away).slice(0, 6)}</span>
            <span className="text-aqua tnum text-xs w-8">{it.minute != null ? `${it.minute}'` : ''}</span>
            <span className="flex-1 text-text text-sm truncate">{it.main}{it.sub && <span className="text-hint text-[11px]"> — {it.sub}</span>}</span>
            {onEdit && <button onClick={() => onEdit(it.id)} className="text-aqua text-xs">تعديل</button>}
            <button onClick={() => onDelete(it.id)} className="text-loss text-xs">حذف</button>
          </div>
        ))}
        {items.length === 0 && <p className="text-hint text-xs">لا يوجد</p>}
      </div>
      {form}
    </div>
  );
}

function SideSelect({ match, value, onChange }: { match: EntryMatch; value: string; onChange: (v: string) => void }) {
  return (
    <select value={value} onChange={e => onChange(e.target.value)} className={inputCls}>
      <option value={String(match.home.id)}>{teamLabel(match.home)}</option>
      <option value={String(match.away.id)}>{teamLabel(match.away)}</option>
    </select>
  );
}

// The whole called squad for a side, across all three roles.
function sideNames(s: EntrySide): string[] { return [...s.starters, ...s.subs, ...s.called]; }
function sideCount(s: EntrySide): number { return sideNames(s).length; }

// Names to suggest when entering a goal/card for a team: the saved squad first,
// then the rest of the roster. The squad is often entered only partially, so it
// orders the list but never hides a registered player.
function squadNames(match: EntryMatch, teamId: number, roster: string[]): string[] {
  const named = sideNames(teamId === match.home.id ? match.lineup.home : match.lineup.away);
  return Array.from(new Set([...named, ...roster]));
}

function GoalForm({ token, match, players, onAdd, editGoal, onCancelEdit }: {
  token: string; match: EntryMatch; players: Record<number, EntryPlayer[]>; onAdd: (m: EntryMatch) => void;
  editGoal?: EntryGoal | null; onCancelEdit?: () => void;
}) {
  const [teamId, setTeamId] = useState(String(match.home.id));
  const [scorer, setScorer] = useState(''); const [assist, setAssist] = useState('');
  const [minute, setMinute] = useState(''); const [pen, setPen] = useState(false); const [og, setOg] = useState(false);
  const [busy, setBusy] = useState(false);
  // The side selector picks who the goal counts for. An own goal is put in by
  // an opponent, so the names to choose from come from the other team.
  const otherId = Number(teamId) === match.home.id ? match.away.id : match.home.id;
  const scorerTeamId = og ? otherId : Number(teamId);
  const list = squadNames(match, scorerTeamId, (players[scorerTeamId] ?? []).map(p => p.name));

  // In edit mode, load the chosen goal into the fields (and clear back to a
  // blank add-form when the edit is cancelled or saved). team_id is always the
  // credited side, so it drives the selector even for an own goal.
  useEffect(() => {
    if (editGoal) {
      setTeamId(String(editGoal.team_id));
      setScorer(editGoal.scorer); setAssist(editGoal.assist ?? '');
      setMinute(editGoal.minute != null ? String(editGoal.minute) : '');
      setPen(editGoal.is_penalty); setOg(editGoal.is_own_goal);
    } else {
      setScorer(''); setAssist(''); setMinute(''); setPen(false); setOg(false);
    }
  }, [editGoal]);

  const submit = async () => {
    if (!scorer.trim()) return;
    setBusy(true);
    try {
      const body = { team_id: Number(teamId), scorer, assist: assist || undefined, minute: minute || undefined, is_penalty: pen, is_own_goal: og };
      const m = editGoal ? await apiUpdateGoal(token, editGoal.id, body) : await apiAddGoal(token, match.id, body);
      onAdd(m);
      if (!editGoal) { setScorer(''); setAssist(''); setMinute(''); setPen(false); setOg(false); }
    } finally { setBusy(false); }
  };

  return (
    <div className={`border-t pt-3 space-y-2 ${editGoal ? 'border-aqua/40' : 'border-bdr/50'}`}>
      {editGoal && <p className="text-aqua text-[11px] font-bold">✎ تعديل هدف</p>}
      <datalist id={`pl-${scorerTeamId}`}>{list.map(n => <option key={n} value={n} />)}</datalist>
      <div className="grid grid-cols-2 gap-2">
        <SideSelect match={match} value={teamId} onChange={setTeamId} />
        <input value={scorer} onChange={e => setScorer(e.target.value)} list={`pl-${scorerTeamId}`}
          placeholder={og ? 'اسم اللاعب صاحب الهدف العكسي' : 'اسم الهدّاف'} className={inputCls} />
        {!og && <input value={assist} onChange={e => setAssist(e.target.value)} list={`pl-${scorerTeamId}`} placeholder="صانع الهدف (اختياري)" className={inputCls} />}
        <input value={minute} onChange={e => setMinute(e.target.value)} type="number" placeholder="الدقيقة" className={inputCls} />
      </div>
      {og && (
        <p className="text-gold text-[11px]">
          الهدف يُحتسب لـ«{loc(Number(teamId) === match.home.id ? match.home.name : match.away.name)}»،
          واللاعب من «{loc(Number(teamId) === match.home.id ? match.away.name : match.home.name)}».
        </p>
      )}
      <div className="flex items-center gap-4 text-xs text-teal">
        <label className="flex items-center gap-1.5"><input type="checkbox" checked={pen} onChange={e => setPen(e.target.checked)} disabled={og} /> ركلة جزاء</label>
        <label className="flex items-center gap-1.5"><input type="checkbox" checked={og} onChange={e => { setOg(e.target.checked); setScorer(''); setAssist(''); if (e.target.checked) setPen(false); }} /> هدف عكسي</label>
        {editGoal && <button onClick={onCancelEdit} className="ms-auto text-hint font-bold px-2">إلغاء</button>}
        <button onClick={submit} disabled={busy || !scorer.trim()} className={`${editGoal ? '' : 'ms-auto'} bg-gold/90 text-on-accent font-bold px-4 py-1.5 rounded-lg disabled:opacity-50`}>
          {editGoal ? 'حفظ التعديل' : '+ إضافة هدف'}
        </button>
      </div>
    </div>
  );
}

function MissedPenForm({ token, match, players, onAdd, editMiss, onCancelEdit }: {
  token: string; match: EntryMatch; players: Record<number, EntryPlayer[]>; onAdd: (m: EntryMatch) => void;
  editMiss?: EntryMissedPen | null; onCancelEdit?: () => void;
}) {
  const [teamId, setTeamId] = useState(String(match.home.id));
  const [player, setPlayer] = useState(''); const [minute, setMinute] = useState('');
  const [outcome, setOutcome] = useState<'saved' | 'off_target'>('saved');
  const [keeper, setKeeper] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // The taker is from the chosen side; the keeper who saved it from the other.
  const otherId = Number(teamId) === match.home.id ? match.away.id : match.home.id;
  const list = squadNames(match, Number(teamId), (players[Number(teamId)] ?? []).map(p => p.name));
  const keepers = squadNames(match, otherId, (players[otherId] ?? []).map(p => p.name));

  useEffect(() => {
    if (editMiss) {
      setTeamId(String(editMiss.team_id)); setPlayer(editMiss.player);
      setMinute(editMiss.minute != null ? String(editMiss.minute) : '');
      setOutcome(editMiss.outcome); setKeeper(editMiss.keeper ?? '');
    } else { setPlayer(''); setMinute(''); setOutcome('saved'); setKeeper(''); }
    setErr(null);
  }, [editMiss]);

  const submit = async () => {
    if (!player.trim()) return;
    setErr(null); setBusy(true);
    try {
      const body = {
        team_id: Number(teamId), player, minute: minute || undefined, outcome,
        keeper: outcome === 'saved' ? keeper : '',
      };
      onAdd(editMiss
        ? await apiUpdateMissedPen(token, editMiss.id, body)
        : await apiAddMissedPen(token, match.id, body));
      if (!editMiss) { setPlayer(''); setMinute(''); setOutcome('saved'); setKeeper(''); }
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
    finally { setBusy(false); }
  };

  return (
    <div className={`border-t pt-3 space-y-2 ${editMiss ? 'border-aqua/40' : 'border-bdr/50'}`}>
      {editMiss && <p className="text-aqua text-[11px] font-bold">✎ تعديل ضربة جزاء ضائعة</p>}
      <datalist id={`plm-${teamId}`}>{list.map(n => <option key={n} value={n} />)}</datalist>
      <datalist id={`plk-${otherId}`}>{keepers.map(n => <option key={n} value={n} />)}</datalist>
      <div className="grid grid-cols-2 gap-2">
        <SideSelect match={match} value={teamId} onChange={v => { setTeamId(v); setPlayer(''); setKeeper(''); }} />
        <input value={player} onChange={e => setPlayer(e.target.value)} list={`plm-${teamId}`} placeholder="اللاعب الذي أهدرها" className={inputCls} />
        <select value={outcome} onChange={e => setOutcome(e.target.value as 'saved' | 'off_target')} className={inputCls}>
          <option value="saved">🧤 تصدّى لها الحارس</option>
          <option value="off_target">↗ خارج المرمى / القائم</option>
        </select>
        <input value={minute} onChange={e => setMinute(e.target.value)} type="number" placeholder="الدقيقة" className={inputCls} />
        {outcome === 'saved' && (
          <input value={keeper} onChange={e => setKeeper(e.target.value)} list={`plk-${otherId}`}
            placeholder="الحارس (اختياري)" className={`${inputCls} col-span-2`} />
        )}
      </div>
      {err && <p className="text-loss text-xs">{err}</p>}
      <div className="flex items-center gap-2">
        {editMiss && <button onClick={onCancelEdit} className="text-hint text-xs font-bold px-2">إلغاء</button>}
        <button onClick={submit} disabled={busy || !player.trim()}
          className="flex-1 bg-gold/90 text-on-accent font-bold py-1.5 rounded-lg text-sm disabled:opacity-50">
          {editMiss ? 'حفظ التعديل' : '+ إضافة ضربة جزاء ضائعة'}
        </button>
      </div>
    </div>
  );
}

const KICK_RESULTS = [
  { v: 'scored',    l: '✓ سجّل' },
  { v: 'missed',   l: '✗ أخطأ' },
  { v: 'saved',    l: '🧤 أوقفه الحارس' },
  { v: 'off_target', l: '↗ خارج الهدف' },
];

function ShootoutKickForm({ token, match, onAdd, editKick, onCancelEdit }: {
  token: string; match: EntryMatch; onAdd: (m: EntryMatch) => void;
  editKick?: EntryShootoutKick | null; onCancelEdit?: () => void;
}) {
  const [teamId, setTeamId] = useState(String(match.home.id));
  const [player, setPlayer] = useState('');
  const [result, setResult] = useState('scored');
  const [winning, setWinning] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (editKick) {
      setTeamId(String(editKick.team_id)); setPlayer(editKick.player);
      setResult(editKick.result); setWinning(editKick.is_winning_kick);
    } else { setPlayer(''); setResult('scored'); setWinning(false); }
    setErr(null);
  }, [editKick]);

  const submit = async () => {
    if (!player.trim()) return;
    setErr(null); setBusy(true);
    try {
      const body = { team_id: Number(teamId), player, result, is_winning_kick: winning };
      onAdd(editKick
        ? await apiUpdateShootoutKick(token, editKick.id, body)
        : await apiAddShootoutKick(token, match.id, body));
      if (!editKick) { setPlayer(''); setResult('scored'); setWinning(false); }
    } catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
    finally { setBusy(false); }
  };

  return (
    <div className={`border-t pt-3 space-y-2 ${editKick ? 'border-aqua/40' : 'border-bdr/50'}`}>
      {editKick && <p className="text-aqua text-[11px] font-bold">✎ تعديل ركلة</p>}
      <div className="grid grid-cols-2 gap-2">
        <SideSelect match={match} value={teamId} onChange={v => { setTeamId(v); setPlayer(''); }} />
        <input value={player} onChange={e => setPlayer(e.target.value)}
          placeholder="اسم اللاعب" className={inputCls} />
        <select value={result} onChange={e => setResult(e.target.value)} className={inputCls}>
          {KICK_RESULTS.map(r => <option key={r.v} value={r.v}>{r.l}</option>)}
        </select>
        <label className="flex items-center gap-2 text-teal text-xs cursor-pointer">
          <input type="checkbox" checked={winning} onChange={e => setWinning(e.target.checked)} />
          الركلة الحاسمة
        </label>
      </div>
      {err && <p className="text-loss text-xs">{err}</p>}
      <div className="flex items-center gap-2">
        {editKick && <button onClick={onCancelEdit} className="text-hint text-xs font-bold px-2">إلغاء</button>}
        <button onClick={submit} disabled={busy || !player.trim()}
          className="flex-1 bg-gold/90 text-on-accent font-bold py-1.5 rounded-lg text-sm disabled:opacity-50">
          {editKick ? 'حفظ التعديل' : '+ إضافة ركلة'}
        </button>
      </div>
    </div>
  );
}

function CardForm({ token, match, players, onAdd, editCard, onCancelEdit }: {
  token: string; match: EntryMatch; players: Record<number, EntryPlayer[]>; onAdd: (m: EntryMatch) => void;
  editCard?: EntryCard | null; onCancelEdit?: () => void;
}) {
  const [teamId, setTeamId] = useState(String(match.home.id));
  const [player, setPlayer] = useState(''); const [type, setType] = useState('yellow'); const [minute, setMinute] = useState('');
  const [busy, setBusy] = useState(false);
  const list = squadNames(match, Number(teamId), (players[Number(teamId)] ?? []).map(p => p.name));

  // Load the chosen card in edit mode; blank the form otherwise.
  useEffect(() => {
    if (editCard) {
      setTeamId(String(editCard.team_id)); setPlayer(editCard.player); setType(editCard.card_type);
      setMinute(editCard.minute != null ? String(editCard.minute) : '');
    } else { setPlayer(''); setType('yellow'); setMinute(''); }
  }, [editCard]);

  const submit = async () => {
    if (!player.trim()) return;
    setBusy(true);
    try {
      const body = { team_id: Number(teamId), player, card_type: type, minute: minute || undefined };
      const m = editCard ? await apiUpdateCard(token, editCard.id, body) : await apiAddCard(token, match.id, body);
      onAdd(m);
      if (!editCard) { setPlayer(''); setMinute(''); }
    } finally { setBusy(false); }
  };

  return (
    <div className={`border-t pt-3 space-y-2 ${editCard ? 'border-aqua/40' : 'border-bdr/50'}`}>
      {editCard && <p className="text-aqua text-[11px] font-bold">✎ تعديل بطاقة</p>}
      <datalist id={`plc-${teamId}`}>{list.map(n => <option key={n} value={n} />)}</datalist>
      <div className="grid grid-cols-2 gap-2">
        <SideSelect match={match} value={teamId} onChange={setTeamId} />
        <input value={player} onChange={e => setPlayer(e.target.value)} list={`plc-${teamId}`} placeholder="اسم اللاعب" className={inputCls} />
        <select value={type} onChange={e => setType(e.target.value)} className={inputCls}>
          <option value="yellow">صفراء</option><option value="second_yellow">صفراء ثانية</option><option value="red">حمراء</option>
        </select>
        <input value={minute} onChange={e => setMinute(e.target.value)} type="number" placeholder="الدقيقة" className={inputCls} />
      </div>
      <div className="flex items-center gap-2">
        {editCard && <button onClick={onCancelEdit} className="text-hint text-xs font-bold px-2">إلغاء</button>}
        <button onClick={submit} disabled={busy || !player.trim()} className="flex-1 bg-yellow/90 text-on-accent font-bold px-4 py-1.5 rounded-lg disabled:opacity-50">
          {editCard ? 'حفظ التعديل' : '+ إضافة بطاقة'}</button>
      </div>
    </div>
  );
}
