'use client';
import { useMemo, useState } from 'react';
import { apiCreateMatch, type EntryTeam, type MStage, type EntryMatchRow } from '@/lib/adminApi';
import { useGroupTeamIds } from '@/lib/useGroupTeamIds';
import { runOcr, imageToPixels } from '@/lib/ocr/ocrEngine';
import { reconstructFixtures } from '@/lib/ocr/gridReconstruct';
import { matchFixtures } from '@/lib/ocr/matchFixtures';

type Loc = { ar: string; en: string };
const loc = (l?: Loc | null) => (l ? l.ar || l.en : '');
// Show the club's own name with its competition alternative name alongside, like
// the public/admin views (club = identity, alias appended). `name` already falls
// back to the club name, so with no alternative only the club name shows.
const teamLabel = (t?: { name?: Loc | null; club_name?: Loc | null }) => {
  const name = loc(t?.name), club = loc(t?.club_name);
  return club && club !== name ? `${club} — ${name}` : name;
};
// "باي" (bye), or its Latin transliteration "by"/"bye", in a scanned fixture means
// the team rests that round — it is not a real match, so such rows are dropped.
const isBye = (s?: string) => {
  const n = (s || '').replace(/[ً-ْـ]/g, '')  // harakat + tatweel
    .replace(/[أإآ]/g, 'ا').replace(/ى/g, 'ي').trim();
  return n === 'باي' || /^bye?$/i.test(n);
};
// "م.ش" (and spacing/dot variants) is the common abbreviation of «مركز شباب»
// (youth centre) — expand it so the scanned name matches the club record.
const expandAbbrev = (s?: string) =>
  (s || '').replace(/(^|\s)م\s*\.?\s*ش(?=\s|$)/g, '$1مركز شباب');
const inputCls = 'w-full bg-darkBg border border-bdr rounded-lg px-2.5 py-2 text-text text-sm outline-none focus:border-aqua';
const cellCls = 'bg-cardBg border border-bdr rounded px-2 py-1 text-text text-xs outline-none focus:border-aqua';

// A yellow warning triangle badge for a field OCR could not read (empty).
// Sits in the field's top-start corner; the parent must be `relative`.
const EmptyFlag = ({ show }: { show: boolean }) =>
  show ? (
    <span className="absolute -top-1.5 start-0.5 text-gold text-[11px] leading-none pointer-events-none" title="لم يُقرأ — عبّئه يدويًا">⚠️</span>
  ) : null;

interface ReviewRow {
  enabled: boolean;
  homeId: string; awayId: string;
  homeReview: boolean; awayReview: boolean;
  venue: string; venueMatched: boolean;
  date: string; time: string; week: string;
  rawHome: string; rawAway: string; rawVenue: string;
}

// The admin describes the rounds BEFORE scanning: round number, its date+time,
// and how many matches it holds. OCR then only reads the team pairings/venue,
// and matches are sliced into rounds by count (table order) — no reliance on the
// unreadable round column or noisy OCR dates.
interface RoundPlan { num: string; date: string; time: string; count: string }

type Phase = 'setup' | 'processing' | 'review' | 'creating' | 'done';

const VENUES_ID = 'import-venues';
const emptyRound = (num: number): RoundPlan => ({ num: String(num), date: '', time: '16:30', count: '' });
// A new round defaults to the previous round's kickoff time and match count (they
// rarely change round to round), so the admin only fills the new date. The number
// increments; the date stays blank because each round is played on its own day.
const nextRound = (prev?: RoundPlan): RoundPlan => ({
  num: String((Number(prev?.num) || 0) + 1),
  date: '',
  time: prev?.time || '16:30',
  count: prev?.count || '',
});

// Slice the OCR'd matches into the planned rounds by count, stamping each match
// with its round's number/date/time. Leftover matches (OCR read more than the
// plan expects) keep their own values so the mismatch is visible.
function applyPlan(rows: ReviewRow[], plan: RoundPlan[]): ReviewRow[] {
  const out = rows.map(r => ({ ...r }));
  let idx = 0;
  for (const p of plan) {
    const c = Number(p.count) || 0;
    for (let k = 0; k < c && idx < out.length; k++, idx++) {
      out[idx] = { ...out[idx], week: p.num, date: p.date || out[idx].date, time: p.time || out[idx].time };
    }
  }
  return out;
}

// Spelling-folded key, close to the server's venue_names.exact_key — only used
// to tell the admin whether a row's venue is a registered (auto-linking) one.
const venueKey = (s: string) => s
  .replace(/[ً-ْٰـ]/g, '')
  .replace(/[أإآٱ]/g, 'ا').replace(/ة/g, 'ه').replace(/ى/g, 'ي').replace(/ؤ/g, 'و').replace(/ئ/g, 'ي')
  .replace(/[٠-٩]/g, d => String('٠١٢٣٤٥٦٧٨٩'.indexOf(d)))
  .replace(/[\s\-_.,،()"'/\\]+/g, '').toLowerCase();

export default function ImportFromPhoto({
  token, cid, teams, stages, venues, directory = [], existing, onCreated, onCancel,
}: {
  token: string; cid: number; teams: EntryTeam[]; stages: MStage[]; venues: string[];
  directory?: string[];
  existing: EntryMatchRow[]; onCreated: () => void; onCancel: () => void;
}) {
  const registered = useMemo(() => new Set(directory.map(venueKey)), [directory]);
  const [stageId, setStageId] = useState('');
  const [groupId, setGroupId] = useState('');
  const [phase, setPhase] = useState<Phase>('setup');
  const [status, setStatus] = useState('');
  const [pct, setPct] = useState(0);
  const [rows, setRows] = useState<ReviewRow[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [created, setCreated] = useState({ ok: 0, fail: 0 });
  const [plan, setPlan] = useState<RoundPlan[]>([emptyRound(1)]);

  const stage = stages.find(s => String(s.id) === stageId);
  const groups = stage?.groups ?? [];
  const isGroupStage = stage?.type === 'group';
  const planTotal = plan.reduce((s, p) => s + (Number(p.count) || 0), 0);

  // Scope both the OCR matcher and the manual dropdowns to the chosen group — a
  // group's fixtures photo only contains that group's teams, so matching against
  // the whole competition risks a wrong same-named pick. Falls back to all teams
  // for a flat (group-less) stage, but shows NO teams while the group's set is
  // loading so OCR can't match an out-of-group team in that window.
  const { ids: groupTeamIds, loading: groupTeamsLoading } = useGroupTeamIds(token, groupId);
  const scopedTeams = useMemo(
    () => (groupTeamIds ? teams.filter(t => groupTeamIds.has(t.id)) : (groupTeamsLoading ? [] : teams)),
    [teams, groupTeamIds, groupTeamsLoading]);

  // Don't let the photo run through OCR until the group's team set has arrived —
  // otherwise the matcher would see zero (or the wrong) candidates.
  const ready = Boolean(stageId) && (!isGroupStage || Boolean(groupId)) && planTotal > 0
    && !groupTeamsLoading;

  const teamOpts = useMemo(
    () => [...scopedTeams].sort((a, b) => teamLabel(a).localeCompare(teamLabel(b), 'ar')), [scopedTeams]);
  // Match against the club's own name AND any competition alternative name: the
  // printed fixtures tables use the official club name, while the alternative is
  // extra branding the admin added — so a team keyed only by its alias would go
  // unrecognised.
  const teamCandidates = useMemo(
    () => scopedTeams.map(t => ({
      id: t.id,
      names: [t.name?.ar, t.name?.en, t.club_name?.ar, t.club_name?.en].filter(Boolean) as string[],
    })), [scopedTeams]);

  const setRow = (i: number, patch: Partial<ReviewRow>) =>
    setRows(rs => rs.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const setPlanRow = (i: number, patch: Partial<RoundPlan>) =>
    setPlan(ps => ps.map((p, j) => (j === i ? { ...p, ...patch } : p)));
  // Grow/shrink the plan to N rounds, numbering new ones after the last.
  const setRoundCount = (n: number) =>
    setPlan(ps => {
      if (n <= ps.length) return ps.slice(0, Math.max(1, n));
      const next = [...ps];
      while (next.length < n) next.push(nextRound(next[next.length - 1]));
      return next;
    });

  const onFile = async (file: File) => {
    setErr(null); setPhase('processing'); setPct(0);
    try {
      setStatus('قراءة الصورة…');
      const px = await imageToPixels(file);
      const words = await runOcr(px, {
        onStage: s => setStatus(
          s === 'download' ? 'تنزيل نموذج التعرّف (مرة واحدة)…'
          : s === 'init' ? 'تهيئة المحرّك…' : 'قراءة الجدول…'),
        onProgress: p => { if (p.total) setPct(Math.round((p.loaded / p.total) * 100)); },
      });
      const rec = reconstructFixtures(words, px.width);
      // Expand «م.ش» → «مركز شباب» in the scanned names before matching, so the
      // abbreviation resolves to the club record (and the raw text shows in full).
      const fixtures = rec.fixtures.map(f => ({
        ...f,
        home: expandAbbrev(f.home),
        away: expandAbbrev(f.away),
        venue: expandAbbrev(f.venue),
      }));
      const matched = matchFixtures(fixtures, teamCandidates, venues);
      // Drop "باي" (bye) rows — a resting team, not a match.
      const played = matched.filter(m => !isBye(m.raw.home) && !isBye(m.raw.away));
      const byes = matched.length - played.length;
      setWarnings([
        ...rec.warnings.filter(w => !w.includes('Round')),
        ...(byes > 0 ? [`تم تجاهل ${byes} صفًّا يحتوي على «باي» (فريق مستريح).`] : []),
      ]);
      const built: ReviewRow[] = played.map(m => ({
        enabled: true,
        homeId: m.home.id ? String(m.home.id) : '',
        awayId: m.away.id ? String(m.away.id) : '',
        homeReview: m.home.needsReview, awayReview: m.away.needsReview,
        venue: m.venue.value, venueMatched: m.venue.matched,
        date: m.date, time: m.time, week: m.week,
        rawHome: m.raw.home, rawAway: m.raw.away, rawVenue: m.raw.venue,
      }));
      setRows(applyPlan(built, plan));
      setPhase('review');
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'تعذّرت قراءة الصورة');
      setPhase('setup');
    }
  };

  const isDup = (r: ReviewRow) =>
    Boolean(r.homeId) && Boolean(r.awayId) && Boolean(r.date) && existing.some(x =>
      !x.deleted_at && x.date === r.date &&
      String(x.home.id) === r.homeId && String(x.away.id) === r.awayId);

  const enabledCount = rows.filter(r => r.enabled && r.homeId && r.awayId).length;

  // Round header shown before the first match of each planned round.
  const roundHeaders = useMemo(() => {
    const map = new Map<number, RoundPlan>();
    let idx = 0;
    for (const p of plan) {
      const c = Number(p.count) || 0;
      if (c > 0) map.set(idx, p);
      idx += c;
    }
    return { map, total: idx };
  }, [plan]);

  const create = async () => {
    setPhase('creating'); setErr(null);
    const group = groups.find(g => String(g.id) === groupId);
    let ok = 0, fail = 0;
    const todo = rows.filter(r => r.enabled && r.homeId && r.awayId);
    for (const r of todo) {
      try {
        await apiCreateMatch(token, cid, {
          home_team_id: Number(r.homeId), away_team_id: Number(r.awayId),
          date: r.date, time: r.time, week: r.week, venue: r.venue, status: 'scheduled',
          stage_id: stageId ? Number(stageId) : undefined,
          group_id: groupId ? Number(groupId) : undefined,
          round: group ? (group.name_ar || group.name_en || '') : undefined,
        });
        ok++;
      } catch { fail++; }
      setCreated({ ok, fail });
    }
    setPhase('done');
    if (ok > 0) onCreated();
  };

  // ── The round-plan editor (used in setup and review) ─────────────────────────
  const planEditor = (
    <div className="bg-darkBg border border-bdr rounded-lg p-2.5 space-y-1.5">
      <div className="flex items-center gap-2">
        <p className="text-teal text-[11px] font-bold">🗓️ جولات الصورة</p>
        <span className="flex-1" />
        <span className="text-hint text-[10px]">عدد الجولات</span>
        <input type="number" min="1" value={plan.length}
          onChange={e => setRoundCount(Math.max(1, Number(e.target.value) || 1))}
          className={cellCls + ' w-14'} />
      </div>
      <div className="grid grid-cols-[3.5rem_9.5rem_8rem_3.5rem_1.4rem] gap-1 text-hint text-[9px] px-0.5">
        <span>جولة</span><span>التاريخ</span><span>الوقت</span><span>عدد</span><span />
      </div>
      {plan.map((p, i) => (
        <div key={i} className="grid grid-cols-[3.5rem_9.5rem_8rem_3.5rem_1.4rem] gap-1 items-center">
          <input type="number" min="1" value={p.num} onChange={e => setPlanRow(i, { num: e.target.value })} className={cellCls} />
          <input type="date" value={p.date} onChange={e => setPlanRow(i, { date: e.target.value })} className={cellCls} />
          <input type="time" value={p.time} onChange={e => setPlanRow(i, { time: e.target.value })} className={cellCls} />
          <input type="number" min="0" value={p.count} onChange={e => setPlanRow(i, { count: e.target.value })} placeholder="0" className={cellCls} />
          <button onClick={() => setPlan(ps => ps.length > 1 ? ps.filter((_, j) => j !== i) : ps)}
            className="text-loss text-xs" aria-label="حذف">✕</button>
        </div>
      ))}
      <div className="flex items-center gap-2 pt-0.5">
        <button onClick={() => setPlan(ps => [...ps, nextRound(ps[ps.length - 1])])}
          className="text-teal text-[11px] font-bold">+ جولة</button>
        <span className="flex-1" />
        <span className="text-hint text-[10px]">إجمالي {planTotal} مباراة</span>
      </div>
    </div>
  );

  // ── setup / processing ───────────────────────────────────────────────────────
  if (phase === 'setup' || phase === 'processing') {
    return (
      <div className="bg-cardBg2 border border-aqua/30 rounded-2xl p-4 space-y-3">
        <div className="flex items-center justify-between">
          <p className="text-aqua font-bold text-sm">📷 استيراد المباريات من صورة</p>
          <button onClick={onCancel} className="text-hint text-xs font-bold">✕ إغلاق</button>
        </div>
        <p className="text-hint text-[11px] leading-relaxed">
          اختر الدور، ثم عرّف جولات الصورة (رقم/تاريخ/وقت/عدد المباريات)، ثم ارفع الصورة.
          يقرأ النظام الفرق فقط ويوزّعها على الجولات بالترتيب. تتم القراءة على جهازك.
        </p>
        <div className="grid grid-cols-2 gap-3">
          <select value={stageId} onChange={e => { setStageId(e.target.value); setGroupId(''); }} className={inputCls}>
            <option value="">— اختر الدور</option>
            {stages.map(s => <option key={s.id} value={s.id}>{s.name_ar || s.name_en || s.type}</option>)}
          </select>
          {isGroupStage && groups.length > 0 ? (
            <select value={groupId} onChange={e => setGroupId(e.target.value)} className={inputCls}>
              <option value="">— اختر المجموعة</option>
              {groups.map(g => <option key={g.id} value={g.id}>{g.name_ar || g.name_en || `مجموعة ${g.id}`}</option>)}
            </select>
          ) : <div />}
        </div>

        {planEditor}

        {phase === 'processing' ? (
          <div className="bg-darkBg border border-bdr rounded-xl p-3 space-y-2">
            <p className="text-teal text-xs">{status}</p>
            {pct > 0 && (
              <div className="h-1.5 bg-cardBg rounded-full overflow-hidden">
                <div className="h-full bg-aqua rounded-full transition-all" style={{ width: `${pct}%` }} />
              </div>
            )}
          </div>
        ) : (
          <label className={`block text-center border-2 border-dashed rounded-xl py-6 cursor-pointer transition-colors ${
            ready ? 'border-aqua/40 text-aqua hover:bg-aqua/10' : 'border-bdr text-hint opacity-50 cursor-not-allowed'}`}>
            <input type="file" accept="image/*" disabled={!ready} className="hidden"
              onChange={e => { const f = e.target.files?.[0]; if (f) onFile(f); e.target.value = ''; }} />
            {ready ? '📤 اختر صورة الجدول' : 'اختر الدور وعرّف الجولات أولاً'}
          </label>
        )}
        {err && <p className="text-loss text-xs">{err}</p>}
      </div>
    );
  }

  // ── review / results ─────────────────────────────────────────────────────────
  const mismatch = roundHeaders.total !== rows.length;
  return (
    <div className="bg-cardBg2 border border-aqua/30 rounded-2xl p-4 space-y-3">
      <div className="flex items-center justify-between">
        <p className="text-aqua font-bold text-sm">📋 مراجعة {rows.length} مباراة</p>
        <button onClick={onCancel} className="text-hint text-xs font-bold">✕ إغلاق</button>
      </div>

      {warnings.length > 0 && (
        <div className="bg-gold/10 border border-gold/30 rounded-lg px-3 py-2 space-y-0.5">
          {warnings.map((w, i) => <p key={i} className="text-gold text-[11px]">⚠️ {w}</p>)}
        </div>
      )}

      {phase === 'done' ? (
        <div className="bg-darkBg border border-bdr rounded-xl p-4 text-center space-y-2">
          <p className="text-win font-bold text-sm">✅ تم إنشاء {created.ok} مباراة</p>
          {created.fail > 0 && <p className="text-loss text-xs">فشل {created.fail}</p>}
          <button onClick={onCancel} className="text-aqua text-xs font-bold">إغلاق</button>
        </div>
      ) : (
        <>
          {planEditor}
          <div className="flex items-center gap-2">
            {mismatch && (
              <span className="text-gold text-[11px]">
                ⚠️ الخطة {roundHeaders.total} مباراة، وقرأنا {rows.length} — عدّل الأعداد ثم طبّق
              </span>
            )}
            <span className="flex-1" />
            <button onClick={() => setRows(rs => applyPlan(rs, plan))}
              className="text-aqua text-[11px] font-bold border border-aqua/40 rounded px-3 py-1 hover:bg-aqua/10">
              طبّق الخطة على المباريات
            </button>
          </div>

          <datalist id={VENUES_ID}>{venues.map(v => <option key={v} value={v} />)}</datalist>
          <div className="space-y-2">
            {rows.map((r, i) => {
              const header = roundHeaders.map.get(i);
              const homeWarn = !r.homeId || r.homeReview;
              const awayWarn = !r.awayId || r.awayReview;
              return (
                <div key={i}>
                  {header && (
                    <p className="text-aqua text-[11px] font-bold mt-2 mb-1 border-b border-aqua/20 pb-1">
                      الجولة {header.num} · {header.date || '—'} · {header.time}
                    </p>
                  )}
                  <div className={`rounded-xl border p-2.5 space-y-2 ${
                    r.enabled ? 'bg-darkBg border-bdr' : 'bg-darkBg/40 border-bdr/50 opacity-60'}`}>
                    <div className="flex items-center gap-2">
                      <input type="checkbox" checked={r.enabled} onChange={e => setRow(i, { enabled: e.target.checked })} />
                      <span className="text-hint text-[10px]">#{i + 1}</span>
                      {isDup(r) && <span className="text-gold text-[10px] font-bold">↻ موجودة</span>}
                      <span className="flex-1" />
                      <span className="text-hint text-[9px]">🏠 {r.rawHome} × {r.rawAway}</span>
                    </div>
                    <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-1.5">
                      <select value={r.homeId} onChange={e => setRow(i, { homeId: e.target.value, homeReview: false })}
                        className={`${inputCls} ${homeWarn ? 'border-gold' : ''}`}>
                        <option value="">— المضيف ⚠️</option>
                        {teamOpts.map(t => <option key={t.id} value={t.id}>{teamLabel(t)}</option>)}
                      </select>
                      <span className="text-hint text-xs">×</span>
                      <select value={r.awayId} onChange={e => setRow(i, { awayId: e.target.value, awayReview: false })}
                        className={`${inputCls} ${awayWarn ? 'border-gold' : ''}`}>
                        <option value="">— الضيف ⚠️</option>
                        {teamOpts.map(t => <option key={t.id} value={t.id}>{teamLabel(t)}</option>)}
                      </select>
                    </div>
                    <div className="grid grid-cols-3 gap-1.5">
                      <div className="relative">
                        <input type="date" value={r.date} onChange={e => setRow(i, { date: e.target.value })}
                          className={`${inputCls} ${!r.date ? 'border-gold' : ''}`} />
                        <EmptyFlag show={!r.date} />
                      </div>
                      <div className="relative">
                        <input type="time" value={r.time} onChange={e => setRow(i, { time: e.target.value })}
                          className={`${inputCls} ${!r.time ? 'border-gold' : ''}`} />
                        <EmptyFlag show={!r.time} />
                      </div>
                      <div className="relative">
                        <input value={r.week} onChange={e => setRow(i, { week: e.target.value })} placeholder="الجولة"
                          className={`${inputCls} ${!r.week ? 'border-gold' : ''}`} />
                        <EmptyFlag show={!r.week} />
                      </div>
                    </div>
                    <div className="relative">
                      <input value={r.venue} onChange={e => setRow(i, { venue: e.target.value, venueMatched: true })}
                        list={VENUES_ID} placeholder="الملعب"
                        className={`${inputCls} ${!r.venue ? 'border-gold' : !r.venueMatched ? 'border-gold/50' : ''}`} />
                      <EmptyFlag show={!r.venue} />
                      {r.venue.trim() && (registered.has(venueKey(r.venue))
                        ? <p className="text-win text-[10px] mt-0.5">🔗 ملعب مسجّل — ستُربط المباراة به</p>
                        : <p className="text-gold text-[10px] mt-0.5">⚠ اسم غير مسجّل — اختر من القائمة أو راجعه لاحقًا في «توحيد الملاعب»</p>)}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {err && <p className="text-loss text-xs">{err}</p>}
          <button onClick={create} disabled={phase === 'creating' || enabledCount === 0}
            className="w-full bg-aqua text-on-accent font-extrabold py-2.5 rounded-xl disabled:opacity-50">
            {phase === 'creating'
              ? `جارٍ الإنشاء… ${created.ok}/${enabledCount}`
              : `تأكيد وإنشاء ${enabledCount} مباراة`}
          </button>
        </>
      )}
    </div>
  );
}
