'use client';
// Builder for a knockout stage's tree. Rounds are columns, ties are boxes.
// A team or a tie is placed into a side either by dragging it (mouse) or by
// tapping it and then tapping the side (touch screens, where dragging doesn't
// work). Who went through is worked out on the server, so every change reloads
// the tree it returns.
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  apiKoTree, apiKoCreateTie, apiKoUpdateTie, apiKoDeleteTie, apiKoRoundNames, apiKoCreateMatches,
  type KoTree, type KoTie, type KoSide, type KoSideIn, type MTeam,
} from '@/lib/adminApi';
import { foldSearch } from '@/lib/utils';

type Pick = { kind: 'team'; id: number } | { kind: 'tie'; id: number } | null;
type SideKey = 'a' | 'b';

const msg = (e: unknown) => (e instanceof Error ? e.message : 'خطأ');
const inputCls = 'w-full bg-darkBg border border-bdr rounded-lg px-2 py-1.5 text-text text-xs outline-none focus:border-aqua';
const STATUS: Record<string, string> = {
  scheduled: 'مجدولة', live: 'جارية', completed: 'انتهت', postponed: 'مؤجلة', cancelled: 'ملغاة',
};

export default function KnockoutBuilder({ token, stageId, compTeams }: {
  token: string; stageId: number; compTeams: MTeam[];
}) {
  const [tree, setTree] = useState<KoTree | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pick, setPick] = useState<Pick>(null);
  const [q, setQ] = useState('');
  const [editRound, setEditRound] = useState<{ no: number; ar: string; en: string } | null>(null);
  // The slot being typed into, with its text and the highlighted suggestion.
  const [typing, setTyping] = useState<{ tie: number; side: SideKey; text: string; idx: number } | null>(null);
  // Which side hosts the first leg, per tie, until its matches are created.
  const [homeOf, setHomeOf] = useState<Record<number, SideKey>>({});

  const load = useCallback(() => {
    apiKoTree(token, stageId).then(setTree).catch(e => setErr(msg(e)));
  }, [token, stageId]);
  useEffect(() => { load(); }, [load]);

  const run = async (p: () => Promise<KoTree>) => {
    setErr(null); setBusy(true);
    try { setTree(await p()); } catch (e) { setErr(msg(e)); load(); } finally { setBusy(false); }
  };

  const teamName = useCallback((id: number | null) => {
    const t = compTeams.find(x => x.id === id);
    if (!t) return '';
    const alt = t.name_ar && t.name_ar !== t.club_name ? ` — ${t.name_ar}` : '';
    return `${t.club_name || t.name_ar || ''}${alt}`;
  }, [compTeams]);

  const ties = useMemo(() => tree?.ties ?? [], [tree]);
  const byId = useMemo(() => new Map(ties.map(t => [t.id, t])), [ties]);
  const main = ties.filter(t => !t.is_third_place);
  const third = ties.filter(t => t.is_third_place);
  const lastRound = Math.max(1, ...main.map(t => t.round_no));
  const columns = Array.from({ length: lastRound }, (_, i) => i + 1).map(no => ({
    no,
    name: tree?.rounds.find(r => r.round_no === no),
    ties: main.filter(t => t.round_no === no).sort((x, y) => x.slot - y.slot || x.number - y.number),
  }));
  const thirdName = tree?.rounds.find(r => r.round_no === 0);
  const nextNumber = Math.max(0, ...ties.map(t => t.number)) + 1;

  // Teams not yet placed in a box, for the pool.
  const placed = new Set(ties.flatMap(t => [t.a.team_id, t.b.team_id]).filter(Boolean));
  const pool = compTeams.filter(t => !placed.has(t.id))
    .filter(t => !q.trim() || foldSearch(`${t.club_name} ${t.name_ar ?? ''}`).includes(foldSearch(q)));

  // ── actions ──
  const addTie = (round: number, extra: Record<string, unknown> = {}) => run(() => apiKoCreateTie(token, stageId, {
    number: nextNumber, round_no: round,
    slot: main.filter(t => t.round_no === round).length, ...extra,
  }));
  const addThird = () => {
    // The two semi-finals' losers by default; they can be changed like any side.
    const semis = main.filter(t => t.round_no === lastRound - 1);
    const side = (t?: KoTie): KoSideIn => (t ? { from_tie_id: t.id, takes: 'loser' } : {});
    return addTie(lastRound, { is_third_place: true, slot: 0, a: side(semis[0]), b: side(semis[1]) });
  };
  const setSide = (t: KoTie, key: SideKey, side: KoSideIn) =>
    run(() => apiKoUpdateTie(token, t.id, { [key]: side }));
  const place = (t: KoTie, key: SideKey, what: Pick) => {
    if (!what) return;
    setPick(null);
    if (what.kind === 'team') return setSide(t, key, { team_id: what.id });
    if (what.id === t.id) return;
    return setSide(t, key, { from_tie_id: what.id, takes: t.is_third_place ? 'loser' : 'winner' });
  };
  const flipTakes = (t: KoTie, key: SideKey) => {
    const s = t[key];
    if (s.from_tie_id) setSide(t, key, { from_tie_id: s.from_tie_id, takes: s.takes === 'loser' ? 'winner' : 'loser' });
  };
  const move = async (col: KoTie[], i: number, dir: -1 | 1) => {
    const order = [...col];
    const j = i + dir;
    if (j < 0 || j >= order.length) return;
    [order[i], order[j]] = [order[j], order[i]];
    setErr(null); setBusy(true);
    try {
      for (const [k, t] of order.entries()) if (t.slot !== k) await apiKoUpdateTie(token, t.id, { slot: k });
    } catch (e) { setErr(msg(e)); } finally { setBusy(false); load(); }
  };
  const renumber = (t: KoTie) => {
    const v = prompt('رقم المباراة', String(t.number));
    const n = Number(v);
    if (v != null && n > 0 && n !== t.number) run(() => apiKoUpdateTie(token, t.id, { number: n }));
  };
  const remove = (t: KoTie) => {
    if (confirm(`حذف المباراة م ${t.number} من الشجرة؟`)) run(() => apiKoDeleteTie(token, t.id));
  };
  // A new round at position `pos` (before a round, or after it = before the
  // next one). Every tie from `pos` on moves one round later, the latest first
  // so each move keeps its feeders earlier as the server requires, and typed
  // round names move with their round. Then the new round gets its first match.
  const insertRound = async (pos: number) => {
    setErr(null); setBusy(true);
    try {
      for (const t of [...ties].filter(t => t.round_no >= pos).sort((x, y) => y.round_no - x.round_no)) {
        await apiKoUpdateTie(token, t.id, { round_no: t.round_no + 1 });
      }
      const custom = (tree?.rounds ?? []).filter(r => r.custom && r.round_no >= pos);
      if (custom.length) {
        const names = Array.from({ length: lastRound + 2 - pos }, (_, i) => pos + i).map(no => {
          const from = custom.find(r => r.round_no === no - 1);
          return { round_no: no, name_ar: from?.name.ar ?? '', name_en: from?.name.en ?? '' };
        });
        await apiKoRoundNames(token, stageId, names);
      }
      setTree(await apiKoCreateTie(token, stageId, { number: nextNumber, round_no: pos, slot: 0 }));
    } catch (e) { setErr(msg(e)); load(); } finally { setBusy(false); }
  };

  const saveRound = () => {
    if (!editRound) return;
    const r = editRound;
    setEditRound(null);
    run(() => apiKoRoundNames(token, stageId, [{ round_no: r.no, name_ar: r.ar, name_en: r.en }]));
  };

  // ── drag & drop ──
  const dragData = (e: React.DragEvent, p: Pick) => {
    if (!p) return;
    e.dataTransfer.setData('text/plain', `${p.kind}:${p.id}`);
    e.dataTransfer.effectAllowed = 'move';
  };
  const dropped = (e: React.DragEvent): Pick => {
    const [kind, id] = e.dataTransfer.getData('text/plain').split(':');
    const n = Number(id);
    return (kind === 'team' || kind === 'tie') && n ? { kind, id: n } : null;
  };

  if (!tree) return err ? <p className="text-loss text-xs">{err}</p> : <p className="text-hint text-xs">…</p>;

  const sideLabel = (s: KoSide) => {
    if (s.team_id) return { main: teamName(s.team_id), sub: null };
    if (s.from_tie_id) {
      const src = byId.get(s.from_tie_id);
      const word = s.takes === 'loser' ? 'خاسر' : 'فائز';
      return { main: `${word} م ${src?.number ?? '?'}`, sub: s.team ? teamName(s.team) : null };
    }
    return null;
  };

  // Plain render helpers (not components), so typing in a field never remounts it.
  // Suggestions for a slot: teams not placed yet, and the winners / losers of
  // earlier matches. Typing a number («17» or «م ١٧») finds the match; typing
  // part of a name finds the team.
  type Opt = { key: string; label: string; side: KoSideIn };
  const optionsFor = (t: KoTie, text: string): Opt[] => {
    const digits = text.replace(/[٠-٩]/g, d => String('٠١٢٣٤٥٦٧٨٩'.indexOf(d))).replace(/\D/g, '');
    const q = foldSearch(text.trim());
    const earlier = ties.filter(o => o.id !== t.id && !o.is_third_place && o.round_no < t.round_no)
      .sort((x, y) => y.round_no - x.round_no || x.number - y.number);
    const takesOrder = t.is_third_place ? (['loser', 'winner'] as const) : (['winner', 'loser'] as const);
    const tieOpts: Opt[] = takesOrder.flatMap(takes => earlier.map(o => ({
      key: `${takes}-${o.id}`,
      label: `${takes === 'loser' ? 'خاسر' : 'فائز'} م ${o.number}`,
      side: { from_tie_id: o.id, takes },
      num: o.number,
    }))).filter(o => digits ? String(o.num).startsWith(digits)
      : !q || foldSearch(o.label).includes(q))
      .map(({ key, label, side }) => ({ key, label, side }));
    const teamOpts: Opt[] = digits ? [] : compTeams.filter(x => !placed.has(x.id))
      .filter(x => !q || foldSearch(teamName(x.id)).includes(q))
      .map(x => ({ key: `team-${x.id}`, label: teamName(x.id), side: { team_id: x.id } }));
    // With nothing typed, the previous round's winners come first.
    const opts = !q && !digits ? [...tieOpts.slice(0, earlier.filter(o => o.round_no === t.round_no - 1).length), ...teamOpts]
      : [...tieOpts, ...teamOpts];
    return opts.slice(0, 8);
  };
  const choose = (t: KoTie, k: SideKey, o?: Opt) => {
    setTyping(null);
    if (o) setSide(t, k, o.side);
  };

  const sideSlot = (t: KoTie, k: SideKey) => {
    const s = t[k];
    const label = sideLabel(s);
    const locked = t.matches.length > 0;
    const won = t.winner != null && s.team === t.winner;
    if (typing && typing.tie === t.id && typing.side === k) {
      const opts = optionsFor(t, typing.text);
      const idx = Math.min(typing.idx, Math.max(0, opts.length - 1));
      return (
        <div key={k} className="space-y-1">
          <input autoFocus value={typing.text} placeholder="اكتب اسم فريق أو رقم مباراة"
            onChange={e => setTyping({ ...typing, text: e.target.value, idx: 0 })}
            onKeyDown={e => {
              if (e.key === 'Enter') { e.preventDefault(); choose(t, k, opts[idx]); }
              else if (e.key === 'Escape') setTyping(null);
              else if (e.key === 'ArrowDown') { e.preventDefault(); setTyping({ ...typing, idx: Math.min(idx + 1, opts.length - 1) }); }
              else if (e.key === 'ArrowUp') { e.preventDefault(); setTyping({ ...typing, idx: Math.max(idx - 1, 0) }); }
            }}
            onBlur={() => setTyping(null)}
            className={inputCls} />
          <ul className="bg-darkBg border border-bdr rounded-lg max-h-48 overflow-y-auto">
            {opts.map((o, n) => (
              // onMouseDown, not onClick: it runs before the input's blur closes the list.
              <li key={o.key} onMouseDown={e => { e.preventDefault(); choose(t, k, o); }}
                className={`px-2 py-1.5 text-[11px] cursor-pointer truncate
                  ${n === idx ? 'bg-aqua/15 text-aqua font-bold' : 'text-text hover:bg-aqua/10'}`}>
                {o.label}
              </li>
            ))}
            {opts.length === 0 && <li className="px-2 py-1.5 text-[11px] text-hint">لا توجد نتائج</li>}
          </ul>
        </div>
      );
    }
    return (
      <div key={k}
        onDragOver={e => { if (!locked) e.preventDefault(); }}
        onDrop={e => { e.preventDefault(); if (!locked) place(t, k, dropped(e)); }}
        onClick={() => {
          if (locked) return;
          if (pick) place(t, k, pick);
          else setTyping({ tie: t.id, side: k, text: '', idx: 0 });
        }}
        className={`flex items-center gap-1 rounded-lg border px-2 py-1.5 min-h-[34px] text-[11px]
          ${pick && !locked ? 'border-aqua border-dashed cursor-pointer bg-aqua/5' : `border-bdr bg-darkBg/60 ${locked ? '' : 'cursor-text'}`}
          ${won ? 'text-aqua font-bold' : 'text-text'}`}>
        <div className="flex-1 min-w-0">
          {label ? (
            <>
              <p className="truncate">{label.main}</p>
              {label.sub && <p className="truncate text-hint text-[10px]">{label.sub}</p>}
            </>
          ) : (
            <p className="text-hint italic truncate">{pick ? 'اضغط للوضع هنا' : 'اضغط واكتب فريقًا أو رقم مباراة'}</p>
          )}
        </div>
        {!locked && s.from_tie_id != null && (
          <button onClick={e => { e.stopPropagation(); flipTakes(t, k); }} title="فائز / خاسر"
            className="text-gold text-[10px] font-bold flex-shrink-0">⇄</button>
        )}
        {!locked && label && (
          <button onClick={e => { e.stopPropagation(); setSide(t, k, {}); }} title="إفراغ"
            className="text-loss text-xs flex-shrink-0">×</button>
        )}
      </div>
    );
  };

  const tieCard = (t: KoTie, col?: KoTie[], i?: number) => {
    const home = homeOf[t.id] ?? 'a';
    const ready = t.a.team != null && t.b.team != null;
    const picked = pick?.kind === 'tie' && pick.id === t.id;
    return (
      <div key={t.id} className={`rounded-xl border p-2 space-y-1.5 ${picked ? 'border-gold bg-gold/5' : 'border-bdr bg-cardBg'}`}>
        <div className="flex items-center gap-1">
          {/* The handle: drag it (or tap it) onto a side of a later match. */}
          <span draggable onDragStart={e => dragData(e, { kind: 'tie', id: t.id })}
            onClick={() => setPick(picked ? null : { kind: 'tie', id: t.id })}
            title="اسحب إلى مباراة في الدور التالي" role="button"
            className="cursor-grab select-none text-aqua font-extrabold text-xs bg-aqua/10 rounded-md px-1.5 py-0.5">
            ⠿ م {t.number}
          </span>
          <button onClick={() => renumber(t)} className="text-hint text-[10px]" title="تغيير الرقم">✎</button>
          <select value={t.legs} disabled={t.matches.length > 0}
            onChange={e => run(() => apiKoUpdateTie(token, t.id, { legs: Number(e.target.value) }))}
            className="bg-darkBg border border-bdr rounded-md text-[10px] text-text px-1 py-0.5 disabled:opacity-50">
            <option value={1}>مباراة واحدة</option>
            <option value={2}>ذهاب وإياب</option>
          </select>
          <span className="flex-1" />
          {col && i != null && (
            <>
              <button onClick={() => move(col, i, -1)} disabled={i === 0} title="قبل" className="text-aqua text-[10px] disabled:opacity-25">▲</button>
              <button onClick={() => move(col, i, 1)} disabled={i === col.length - 1} title="بعد" className="text-aqua text-[10px] disabled:opacity-25">▼</button>
            </>
          )}
          <button onClick={() => remove(t)} className="text-loss text-[10px] font-bold">حذف</button>
        </div>
        {sideSlot(t, 'a')}
        {sideSlot(t, 'b')}
        {t.score && (
          <p className="text-[10px] text-hint">
            النتيجة {t.score.a}–{t.score.b}
            {t.score.a_pens != null && ` (ترجيح ${t.score.a_pens}–${t.score.b_pens})`}
            {t.winner != null && <span className="text-aqua font-bold"> · المتأهل: {teamName(t.winner)}</span>}
          </p>
        )}
        {t.matches.length > 0 ? (
          <ul className="space-y-0.5">
            {t.matches.map(m => (
              <li key={m.id} className="text-[10px] text-hint truncate">
                {t.legs === 2 ? (m.leg === 1 ? 'ذهاب' : 'إياب') : 'المباراة'}: {teamName(m.home_team_id)}
                {m.home_score != null ? ` ${m.home_score}–${m.away_score} ` : ' × '}
                {teamName(m.away_team_id)} · {STATUS[m.status] ?? m.status}
              </li>
            ))}
          </ul>
        ) : ready ? (
          <div className="flex items-center gap-1">
            <select value={home} onChange={e => setHomeOf(h => ({ ...h, [t.id]: e.target.value as SideKey }))}
              className="flex-1 min-w-0 bg-darkBg border border-bdr rounded-md text-[10px] text-text px-1 py-1">
              <option value="a">{t.legs === 2 ? 'الذهاب' : 'الأرض'}: {teamName(t.a.team)}</option>
              <option value="b">{t.legs === 2 ? 'الذهاب' : 'الأرض'}: {teamName(t.b.team)}</option>
            </select>
            <button disabled={busy} onClick={() => run(() => apiKoCreateMatches(token, t.id, home))}
              className="bg-aqua text-on-accent font-bold text-[10px] px-2 py-1 rounded-md whitespace-nowrap disabled:opacity-50">
              {t.legs === 2 ? 'إنشاء المباراتين' : 'إنشاء المباراة'}
            </button>
          </div>
        ) : null}
      </div>
    );
  };

  const roundHeader = (no: number, name?: { name: { ar: string; en: string }; custom: boolean }) =>
    editRound?.no === no ? (
      <div className="space-y-1">
        <input value={editRound.ar} onChange={e => setEditRound({ ...editRound, ar: e.target.value })}
          placeholder="الاسم (فارغ = تلقائي)" className={inputCls} autoFocus />
        <input value={editRound.en} onChange={e => setEditRound({ ...editRound, en: e.target.value })}
          placeholder="English name" dir="ltr" className={inputCls} />
        <div className="flex gap-2">
          <button onClick={saveRound} className="bg-aqua text-on-accent font-bold text-[10px] px-3 py-1 rounded-md">حفظ</button>
          <button onClick={() => setEditRound(null)} className="text-hint text-[10px]">إلغاء</button>
        </div>
      </div>
    ) : (
      <button className="w-full flex items-center justify-center gap-1 text-teal text-[11px] font-bold"
        onClick={() => setEditRound({ no, ar: name?.custom ? name.name.ar : '', en: name?.custom ? name.name.en : '' })}
        title="تغيير اسم الدور">
        <span className="truncate">{name?.name.ar ?? `الدور ${no}`}</span>
        <span className="text-hint text-[10px]">✎</span>
      </button>
    );

  return (
    <div className="space-y-3">
      <p className="text-hint text-[11px] leading-relaxed">
        كل قسم دور (الأول في الأعلى والنهائي في الأسفل)، وكل مربع مباراة. اضغط على خانة واكتب جزءًا من اسم الفريق، أو رقم مباراة سابقة ليذهب فائزها إليها
        (⇄ للتبديل بين الفائز والخاسر)، ثم اختر من القائمة. السحب من قائمة الفرق ما زال يعمل.
        أسماء الأدوار تلقائية من مكانها قبل النهائي، ويمكن تغييرها.
      </p>
      {err && <p className="text-loss text-xs">{err}</p>}

      {/* Teams not placed yet */}
      <div className="bg-darkBg/50 border border-bdr rounded-xl p-2 space-y-2">
        <div className="flex items-center gap-2">
          <p className="text-teal text-[11px] font-bold whitespace-nowrap">فرق لم توضع بعد ({pool.length})</p>
          <input value={q} onChange={e => setQ(e.target.value)} placeholder="بحث" className={inputCls} />
        </div>
        <div className="flex flex-wrap gap-1.5 max-h-32 overflow-y-auto">
          {pool.map(t => {
            const picked = pick?.kind === 'team' && pick.id === t.id;
            return (
              <span key={t.id} draggable onDragStart={e => dragData(e, { kind: 'team', id: t.id })}
                onClick={() => setPick(picked ? null : { kind: 'team', id: t.id })} role="button"
                className={`cursor-grab select-none text-[11px] rounded-full border px-2.5 py-1
                  ${picked ? 'border-gold bg-gold/10 text-gold font-bold' : 'border-bdr bg-cardBg text-text'}`}>
                {teamName(t.id)}
              </span>
            );
          })}
          {pool.length === 0 && <p className="text-hint text-[11px]">كل الفرق في الشجرة</p>}
        </div>
      </div>
      {pick && (
        <p className="text-gold text-[11px] font-bold">
          {pick.kind === 'team' ? `اختر خانة لـ ${teamName(pick.id)}` : `اختر خانة يذهب إليها فائز م ${byId.get(pick.id)?.number}`}
          <button onClick={() => setPick(null)} className="text-hint font-normal ms-2">إلغاء</button>
        </p>
      )}

      {main.length === 0 && (
        <button disabled={busy} onClick={() => addTie(1)}
          className="border border-dashed border-aqua/60 rounded-xl px-4 py-2 text-aqua text-[11px] font-bold disabled:opacity-50">
          + أول مباراة
        </button>
      )}

      {/* Rounds stacked, first round on top and the final last. Columns side by
          side did not fit the admin page's width: the later rounds ended up
          past a sideways scroll whose bar sat at the bottom of a long tree. */}
      <div className="space-y-4">
        {columns.map(col => (
          <section key={col.no} className="space-y-2">
            <div className="bg-darkBg/60 border border-bdr rounded-lg px-2 py-1.5">
              {roundHeader(col.no, col.name)}
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
              {col.ties.map((t, i) => tieCard(t, col.ties, i))}
              <button disabled={busy} onClick={() => addTie(col.no)}
                className="border border-dashed border-bdr rounded-xl py-3 text-aqua text-[11px] font-bold disabled:opacity-50">
                + مباراة م {nextNumber}
              </button>
            </div>
            {/* A new round right before or right after this one. Names count back
                from the final, so the others rename themselves. */}
            {col.ties.length > 0 && (
              <div className="flex flex-wrap gap-2">
                <button disabled={busy || lastRound >= 12} onClick={() => insertRound(col.no)}
                  className="border border-dashed border-aqua/50 rounded-lg px-3 py-1.5 text-aqua text-[10px] font-bold disabled:opacity-50">
                  + دور قبل «{col.name?.name.ar ?? `الدور ${col.no}`}»
                </button>
                <button disabled={busy || lastRound >= 12} onClick={() => insertRound(col.no + 1)}
                  className="border border-dashed border-aqua/50 rounded-lg px-3 py-1.5 text-aqua text-[10px] font-bold disabled:opacity-50">
                  + دور بعد «{col.name?.name.ar ?? `الدور ${col.no}`}»
                </button>
              </div>
            )}
          </section>
        ))}
      </div>

      {/* Third place: beside the final in the public tree, kept apart here */}
      <div className="space-y-2 pt-2 border-t border-bdr/50">
        {third.length > 0 ? (
          <div className="space-y-2 sm:w-1/2">
            {roundHeader(0, thirdName)}
            {third.map(t => tieCard(t))}
          </div>
        ) : (
          <button disabled={busy || main.length === 0} onClick={addThird}
            className="border border-dashed border-gold/60 rounded-xl px-4 py-2 text-gold text-[11px] font-bold disabled:opacity-40">
            + مباراة المركز الثالث
          </button>
        )}
      </div>
    </div>
  );
}
