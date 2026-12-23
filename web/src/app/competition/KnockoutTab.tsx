'use client';
// The «الأدوار الإقصائية» tab: a knockout stage's tree, drawn for a phone held
// upright. The final sits in the middle; one half of the tree is above it and
// flows down into it, the other half is below and flows up. Tapping a match
// opens its details; «تتبّع فريق» lights up a team's road and names who it could
// meet in each round. The server works out who went through (services/knockout),
// so this only draws.
import { useEffect, useMemo, useRef, useState } from 'react';
import type { KoSide, KoTie, KoTree, Match, StageInfo, Team } from '@/lib/types';
import { cloudinaryUrl, localize, teamNameLines } from '@/lib/utils';
import EntityLink from '@/components/ui/EntityLink';

const BH = 60;          // box height
const FH = 70;          // the final's box height
const ROW_GAP = 44;     // room for the connectors between rows
const LABEL_H = 16;     // round name above each row
const MIN_BW = 76;      // narrower than this and names become unreadable (4 fit a 360px phone)

type SideKey = 'a' | 'b';
interface Box { tie: KoTie; x: number; y: number; w: number; h: number }
interface Layout { boxes: Map<number, Box>; labels: { y: number; text: string; final?: boolean }[]; width: number; height: number; bw: number; gap: number }

const HUES = [190, 20, 140, 280, 340, 45, 100, 230, 0, 165, 300, 60];
const hue = (s: string) => HUES[[...s].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7) % HUES.length];

// ── layout ────────────────────────────────────────────────────────────────────

/** Positions for every box, or null when the tree has no single final yet (the
 *  tab then lists the rounds instead). */
function buildLayout(tree: KoTree, avail: number, roundName: (r: number) => string): Layout | null {
  const main = tree.ties.filter(t => !t.thirdPlace);
  if (!main.length) return null;
  const byNum = new Map(tree.ties.map(t => [t.number, t]));
  const last = Math.max(...main.map(t => t.round));
  const finals = main.filter(t => t.round === last);
  if (finals.length !== 1) return null;
  const final = finals[0];

  const feeder = (s: KoSide) => (s.from != null && s.takes !== 'loser' ? byNum.get(s.from) : undefined);
  const kids = (t: KoTie) => [feeder(t.a), feeder(t.b)].filter((x): x is KoTie => !!x && !x.thirdPlace);

  // Which half each tie is in, and a top-to-bottom order (side a first).
  const half = new Map<number, 'top' | 'bot'>();
  const order = new Map<number, number>();
  let n = 0;
  const visit = (t: KoTie, h: 'top' | 'bot') => {
    if (half.has(t.number) || t === final) return;
    half.set(t.number, h);
    order.set(t.number, n++);
    kids(t).forEach(k => visit(k, h));
  };
  const fa = feeder(final.a), fb = feeder(final.b);
  if (fa) visit(fa, 'top');
  if (fb) visit(fb, 'bot');
  for (const t of [...main].sort((x, y) => x.round - y.round || x.slot - y.slot)) {
    if (t !== final && !half.has(t.number)) { half.set(t.number, 'bot'); order.set(t.number, n++); }
  }
  const parentOf = new Map<number, KoTie>();
  for (const t of main) for (const k of kids(t)) parentOf.set(k.number, t);

  const row = (h: 'top' | 'bot', r: number) => main
    .filter(t => half.get(t.number) === h && t.round === r)
    .sort((x, y) => order.get(x.number)! - order.get(y.number)!);
  const rounds = (h: 'top' | 'bot') => [...new Set(main.filter(t => half.get(t.number) === h).map(t => t.round))].sort((a, b) => a - b);

  const cols = Math.max(2, ...(['top', 'bot'] as const).flatMap(h => rounds(h).map(r => row(h, r).length)));
  const gap = avail < 480 ? 5 : 10;
  const bw = Math.max(MIN_BW, (avail - gap * (cols - 1)) / cols);
  let width = Math.max(avail, cols * bw + (cols - 1) * gap);
  const step = bw + gap;
  const x = new Map<number, number>();

  // Keep a row's boxes in order and apart; the RTL tree runs right to left.
  const settle = (ties: KoTie[], want: (t: KoTie) => number) => {
    let prev = Infinity;
    for (const t of ties) {
      const v = Math.min(want(t), prev - step);
      x.set(t.number, v);
      prev = v;
    }
    const lo = Math.min(...ties.map(t => x.get(t.number)!)) - bw / 2;
    if (lo < 0) ties.forEach(t => x.set(t.number, x.get(t.number)! - lo));
  };
  for (const h of ['top', 'bot'] as const) {
    const rs = rounds(h);
    if (!rs.length) continue;
    // The fullest row is spread evenly; later rounds sit between their feeders,
    // earlier ones under (or over) the match they feed.
    const anchor = rs.reduce((best, r) => (row(h, r).length > row(h, best).length ? r : best), rs[0]);
    const a = row(h, anchor);
    const right = width / 2 + (a.length * step - gap) / 2;
    a.forEach((t, i) => x.set(t.number, right - i * step - bw / 2));
    for (const r of rs.filter(r => r > anchor)) {
      settle(row(h, r), t => {
        const ks = kids(t).filter(k => x.has(k.number));
        return ks.length ? ks.reduce((s, k) => s + x.get(k.number)!, 0) / ks.length : width / 2;
      });
    }
    for (const r of rs.filter(r => r < anchor).reverse()) {
      settle(row(h, r), t => {
        const p = parentOf.get(t.number);
        if (!p || !x.has(p.number)) return width / 2;
        const sibs = kids(p).filter(k => k.round === r);
        if (sibs.length < 2) return x.get(p.number)!;
        return x.get(p.number)! + (sibs[0] === t ? step / 2 : -step / 2);
      });
    }
  }
  const fw = Math.min(bw * 1.6, 260);
  const fx = fa && fb && x.has(fa.number) && x.has(fb.number)
    ? (x.get(fa.number)! + x.get(fb.number)!) / 2 : width / 2;
  x.set(final.number, fx);
  const third = tree.ties.find(t => t.thirdPlace);
  if (third) {
    let tx = fx - fw / 2 - gap - bw / 2;
    if (tx < bw / 2) tx = fx + fw / 2 + gap + bw / 2;
    x.set(third.number, tx);
  }
  // Wider than the screen only if a row really needs it (then it scrolls).
  width = Math.max(width, fx + fw / 2, ...[...x.entries()]
    .filter(([num]) => num !== final.number).map(([, v]) => v + bw / 2));

  // Rows: the top half from its first round down, the final, then the bottom
  // half from the semi-final down to its first round.
  const boxes = new Map<number, Box>();
  const labels: Layout['labels'] = [];
  let y = 0;
  const putRow = (ties: KoTie[], text: string, isFinal = false) => {
    if (!ties.length) return;
    labels.push({ y, text, final: isFinal });
    y += LABEL_H;
    for (const t of ties) {
      const w = t === final ? fw : bw;
      boxes.set(t.number, { tie: t, x: x.get(t.number)! - w / 2, y, w, h: t === final ? FH : BH });
    }
    if (isFinal && third) boxes.set(third.number, { tie: third, x: x.get(third.number)! - bw / 2, y: y + (FH - BH) / 2, w: bw, h: BH });
    y += (isFinal ? FH : BH) + ROW_GAP;
  };
  for (const r of rounds('top')) putRow(row('top', r), roundName(r));
  putRow([final], roundName(last), true);
  for (const r of [...rounds('bot')].reverse()) putRow(row('bot', r), roundName(r));
  return { boxes, labels, width, height: y - ROW_GAP + 4, bw, gap };
}

// ── a team's road ─────────────────────────────────────────────────────────────

interface Step { tie: KoTie; mine: SideKey; status: 'won' | 'out' | 'open'; from: number | null; viaLose: boolean }

function roadOf(tree: KoTree, team: string): Step[] {
  const ties = tree.ties;
  const next = (num: number, takes: 'winner' | 'loser') =>
    ties.find(t => (['a', 'b'] as const).some(k => t[k].from === num && (t[k].takes ?? 'winner') === takes));
  let cur = ties.find(t => (['a', 'b'] as const).some(k => t[k].from == null && t[k].team === team));
  const steps: Step[] = [];
  let from: number | null = null, viaLose = false;
  let alt: { tie: KoTie; from: number } | null = null;
  for (let guard = 0; cur && guard < 20; guard++) {
    const t: KoTie = cur;
    const mine: SideKey = from == null
      ? (t.a.from == null && t.a.team === team ? 'a' : 'b')
      : (t.a.from === from && (t.a.takes ?? 'winner') === (viaLose ? 'loser' : 'winner') ? 'a' : 'b');
    const status = !t.winner ? 'open' : t.winner === team ? 'won' : 'out';
    steps.push({ tie: t, mine, status, from, viaLose });
    const lose = next(t.number, 'loser');
    if (status === 'open' && lose) alt = { tie: lose, from: t.number };
    if (status === 'out') {
      if (!lose) break;
      from = t.number; cur = lose; viaLose = true; continue;
    }
    from = t.number; cur = next(t.number, 'winner'); viaLose = false;
  }
  if (alt) {
    const t = alt.tie;
    steps.push({ tie: t, mine: t.a.from === alt.from ? 'a' : 'b', status: 'open', from: alt.from, viaLose: true });
  }
  return steps;
}

/** Every team that could still come out of a side. */
function teamsUnder(tree: KoTree, s: KoSide, depth = 0): string[] {
  if (s.team) return [s.team];
  const src = s.from != null ? tree.ties.find(t => t.number === s.from) : undefined;
  if (!src || depth > 20) return [];
  return [...teamsUnder(tree, src.a, depth + 1), ...teamsUnder(tree, src.b, depth + 1)];
}

// ── the tab ───────────────────────────────────────────────────────────────────

export default function KnockoutTab({ trees, teams, matches, stages, locale, track, onTrack }: {
  trees: KoTree[]; teams: Team[]; matches: Match[]; stages: StageInfo[]; locale: string;
  track: string | null; onTrack: (team: string | null) => void;
}) {
  const isAr = locale === 'ar';
  const [stageId, setStageId] = useState<string | null>(null);
  const tree = trees.find(t => t.stageId === stageId)
    ?? trees.find(t => track && t.ties.some(x => x.a.team === track || x.b.team === track))
    ?? trees[trees.length - 1];
  const [open, setOpen] = useState<number | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const [avail, setAvail] = useState(360);

  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const measure = () => setAvail(Math.min(el.clientWidth || 360, 780));
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const teamById = useMemo(() => new Map(teams.map(t => [t.id, t])), [teams]);
  const matchById = useMemo(() => new Map(matches.map(m => [m.id, m])), [matches]);
  const fullName = (id: string | null) => (id ? teamNameLines(teamById.get(id), locale, id).primary : '');
  const shortName = (id: string | null) => {
    if (!id) return '';
    const t = teamById.get(id);
    return localize(t?.shortName, locale, '') || fullName(id);
  };
  const roundName = (r: number) => localize(tree?.rounds.find(x => x.round === r)?.name, locale, '');
  const tieRound = (t: KoTie) => roundName(t.thirdPlace ? 0 : t.round);
  const placeholder = (s: KoSide) => s.from != null
    ? `${s.takes === 'loser' ? (isAr ? 'خاسر' : 'Loser') : (isAr ? 'فائز' : 'Winner')} ${isAr ? 'م' : 'M'} ${s.from}`
    : (isAr ? 'لم يُحدد' : 'TBD');

  const layout = useMemo(() => (tree ? buildLayout(tree, avail, roundName) : null),
    // roundName depends only on tree + locale
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [tree, avail, locale]);

  const inTree = useMemo(() => {
    const ids = new Set<string>();
    tree?.ties.forEach(t => (['a', 'b'] as const).forEach(k => { if (t[k].from == null && t[k].team) ids.add(t[k].team!); }));
    return [...ids].sort((a, b) => fullName(a).localeCompare(fullName(b), 'ar'));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tree, teamById, locale]);
  const trackId = track && inTree.includes(track) ? track : null;
  const road = useMemo(() => (tree && trackId ? roadOf(tree, trackId) : null), [tree, trackId]);
  const onRoad = new Set(road?.map(s => s.tie.number) ?? []);

  // Open on the final, in the middle of the screen, as a phone would want.
  const centred = useRef(false);
  useEffect(() => {
    if (centred.current || !layout || trackId) return;
    centred.current = true;
    const f = wrap.current?.querySelector('[data-final]');
    if (f && window.innerHeight < document.body.scrollHeight) f.scrollIntoView({ block: 'center' });
  }, [layout, trackId]);

  if (!tree) return null;

  const stagePicker = trees.length > 1 && (
    <div className="flex gap-2 overflow-x-auto no-scrollbar">
      {trees.map(t => {
        const st = stages.find(s => s.id === t.stageId);
        const on = t === tree;
        return (
          <button key={t.stageId} onClick={() => setStageId(t.stageId)}
            className={`px-3 py-1.5 rounded-full text-xs font-bold whitespace-nowrap border
              ${on ? 'bg-aqua text-on-accent border-aqua' : 'bg-cardBg text-hint border-bdr'}`}>
            {localize(st?.name, locale, '') || (isAr ? 'الأدوار الإقصائية' : 'Knockout')}
          </button>
        );
      })}
    </div>
  );

  // ── one side of a box ──
  const sideRow = (t: KoTie, k: SideKey) => {
    const s = t[k];
    const id = s.team;
    const score = t.score ? (k === 'a' ? t.score.a : t.score.b) : null;
    const pens = t.score ? (k === 'a' ? t.score.aPens : t.score.bPens) : null;
    const state = !id ? 'tbd' : !t.winner ? '' : t.winner === id ? 'won' : 'lost';
    const me = id != null && id === trackId;
    const logo = id ? teamById.get(id)?.logo : undefined;
    const name = id ? shortName(id) : placeholder(s);
    return (
      <div className={`flex items-center gap-1 min-w-0 text-[11px] leading-tight
        ${state === 'won' ? 'text-aqua font-extrabold' : state === 'lost' ? 'opacity-55' : 'text-text'}
        ${me ? '!text-gold font-extrabold' : ''}`}>
        {logo ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={cloudinaryUrl(logo, 48)} alt="" className="w-4 h-4 rounded-full object-contain flex-shrink-0" />
        ) : (
          <span className="w-4 h-4 rounded-full grid place-items-center text-[9px] font-extrabold text-white flex-shrink-0"
            style={{ background: id ? `hsl(${hue(id)} 55% 42%)` : 'rgb(var(--bdr-rgb))' }}>
            {id ? name.charAt(0) : '؟'}
          </span>
        )}
        <span className={`flex-1 min-w-0 truncate ${state === 'tbd' ? 'italic text-hint' : ''}`}>{name}</span>
        {pens != null && <span className="text-[9px] text-hint">({pens})</span>}
        <span className="font-extrabold min-w-[1ch] text-center">{score ?? ''}</span>
      </div>
    );
  };

  const meta = (t: KoTie) => {
    if (t.thirdPlace) return isAr ? 'المركز الثالث' : '3rd place';
    if (t.legs === 2) return isAr ? 'ذهاب وإياب' : 'Two legs';
    const m = t.matches[0] ? matchById.get(t.matches[0].id) : undefined;
    return m?.date ? `${m.date.slice(8, 10)}/${m.date.slice(5, 7)}` : '';
  };

  const box = (b: Box) => {
    const t = b.tie;
    const isFinal = b.h === FH;
    const cls = trackId ? (onRoad.has(t.number) ? 'ring-2 ring-gold border-gold' : 'opacity-30') : '';
    return (
      <button key={t.number} type="button" onClick={() => setOpen(t.number)} {...(isFinal ? { 'data-final': '' } : {})}
        // w 0 = laid out by the page (the plain list shown before the tree has a final)
        style={b.w ? { top: b.y, left: b.x, width: b.w, height: b.h } : undefined}
        aria-label={`${isAr ? 'مباراة' : 'Match'} ${t.number}`}
        className={`${b.w ? 'absolute' : 'relative w-full h-full'} flex flex-col justify-center gap-0.5 rounded-lg px-1.5 py-1 text-start overflow-hidden
          bg-gradient-to-b from-cardBg to-cardBg2 border
          ${isFinal ? 'border-gold border-[1.5px]' : t.thirdPlace ? 'border-bdr border-dashed' : 'border-bdr'} ${cls}`}>
        <div className="flex justify-between gap-1 text-[9px] font-bold text-hint whitespace-nowrap">
          <span className={isFinal ? 'text-gold font-extrabold' : 'text-aqua font-extrabold'}>{isAr ? 'م' : 'M'} {t.number}</span>
          <span className="truncate">{meta(t)}</span>
        </div>
        {sideRow(t, 'a')}
        {sideRow(t, 'b')}
      </button>
    );
  };

  // ── connectors ──
  const lines = () => {
    if (!layout) return null;
    const { boxes } = layout;
    const out: React.ReactNode[] = [];
    const color = (lit: boolean, mine: boolean) =>
      mine ? 'rgb(var(--gold-rgb))' : lit && !trackId ? 'rgb(var(--accent-rgb))' : 'rgb(var(--bdr-rgb))';
    for (const parent of boxes.values()) {
      for (const k of ['a', 'b'] as const) {
        const s = parent.tie[k];
        if (s.from == null) continue;
        const child = boxes.get(s.from);
        if (!child) continue;
        const mine = onRoad.has(child.tie.number) && onRoad.has(parent.tie.number);
        const lit = s.team != null;
        const cx = child.x + child.w / 2, px = parent.x + parent.w / 2;
        if (s.takes === 'loser') {
          // Dashed, from the side of the semi-final across to the third-place box.
          const y1 = child.y + child.h / 2;
          const below = child.y < parent.y;
          const y2 = below ? parent.y : parent.y + parent.h;
          const x1 = px < cx ? child.x : child.x + child.w;
          out.push(<path key={`l${s.from}`} d={`M${x1} ${y1} H${px} V${y2}`} fill="none" strokeDasharray="4 4"
            stroke={color(lit, mine)} strokeWidth={mine ? 2.4 : 1.4} />);
          continue;
        }
        const childBelow = child.y > parent.y;
        const y1 = childBelow ? child.y : child.y + child.h;
        const y2 = childBelow ? parent.y + parent.h : parent.y;
        const mid = (y1 + y2) / 2;
        out.push(<path key={`w${s.from}`} d={`M${cx} ${y1} V${mid} H${px} V${y2}`} fill="none"
          stroke={color(lit, mine)} strokeWidth={mine ? 2.6 : lit && !trackId ? 2 : 1.4} />);
      }
    }
    return out;
  };

  // ── the road card ──
  const roadCard = road && trackId && (() => {
    const names = (ids: string[]) => ids.length === 1 ? fullName(ids[0])
      : ids.length <= 3 ? ids.map(fullName).join(isAr ? ' أو ' : ' or ')
      : isAr ? `أحد ${ids.length} فرق (${ids.slice(0, 2).map(fullName).join('، ')}…)`
      : `one of ${ids.length} teams (${ids.slice(0, 2).map(fullName).join(', ')}…)`;
    let reached = true;
    return (
      <section className="bg-cardBg border border-gold rounded-xl p-3 space-y-2" aria-live="polite">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-gold font-extrabold text-sm">{isAr ? 'طريق' : 'Road of'} {fullName(trackId)}</h2>
          <button onClick={() => onTrack(null)} className="text-hint text-xs">{isAr ? 'إخفاء' : 'Hide'}</button>
        </div>
        <ol className="space-y-2">
          {road.map((st, i) => {
            const t = st.tie;
            if (i > 0) {
              const p = road[i - 1];
              reached = reached && st.from === p.tie.number && (p.status === 'won' || (st.viaLose && p.status === 'out'));
            }
            const opp = t[st.mine === 'a' ? 'b' : 'a'];
            const oppIds = teamsUnder(tree, opp);
            const oppLabel = opp.team || oppIds.length <= 1 ? names(oppIds.length ? oppIds : [])
              || placeholder(opp) : `${names(oppIds)} · ${placeholder(opp)}`;
            const sc = t.score
              ? (st.mine === 'a' ? `${t.score.a}–${t.score.b}` : `${t.score.b}–${t.score.a}`)
                + (t.score.aPens != null ? ` (${isAr ? 'ترجيح' : 'pens'} ${st.mine === 'a' ? `${t.score.aPens}–${t.score.bPens}` : `${t.score.bPens}–${t.score.aPens}`})` : '')
              : '';
            const final = !t.thirdPlace && !tree.ties.some(x => (['a', 'b'] as const).some(k => x[k].from === t.number && x[k].takes !== 'loser'));
            let note: string; let cls = '';
            if (st.status === 'won') {
              note = final ? (isAr ? `بطل البطولة · ${sc}` : `Champion · ${sc}`)
                : t.thirdPlace ? (isAr ? `المركز الثالث · ${sc}` : `Third place · ${sc}`)
                : (isAr ? `فاز ${sc} وتأهّل` : `Won ${sc}, through`);
              cls = 'text-aqua font-bold';
            } else if (st.status === 'out') {
              const toThird = tree.ties.some(x => x.thirdPlace && (['a', 'b'] as const).some(k => x[k].from === t.number));
              note = t.thirdPlace ? (isAr ? `المركز الرابع · ${sc}` : `Fourth · ${sc}`)
                : toThird ? (isAr ? `خسر ${sc} · يلعب على المركز الثالث` : `Lost ${sc} · plays for third`)
                : (isAr ? `خرج من البطولة · ${sc}` : `Knocked out · ${sc}`);
              cls = 'text-gold font-bold';
            } else if (reached) {
              note = isAr ? 'المباراة القادمة' : 'Next match';
              cls = 'text-text font-bold';
            } else {
              note = isAr ? `إذا ${st.viaLose ? 'خسر' : 'فاز'} في م ${st.from}` : `If it ${st.viaLose ? 'loses' : 'wins'} M ${st.from}`;
              cls = 'text-hint';
            }
            return (
              <li key={`${t.number}-${i}`} className={`grid grid-cols-[5.5rem_1fr] gap-x-2 text-xs ${reached || st.status !== 'open' ? '' : 'opacity-80'}`}>
                <button onClick={() => setOpen(t.number)} className="text-start font-extrabold">
                  {tieRound(t)}<span className="block text-[10px] text-hint font-semibold">{isAr ? 'م' : 'M'} {t.number}</span>
                </button>
                <div className="min-w-0">
                  <p className="font-semibold truncate">{isAr ? 'ضد' : 'vs'} {oppLabel}</p>
                  <p className={`text-[11px] ${cls}`}>{note}</p>
                </div>
              </li>
            );
          })}
        </ol>
      </section>
    );
  })();

  // ── the details sheet ──
  const sheetTie = open != null ? tree.ties.find(t => t.number === open) : undefined;
  const sheet = sheetTie && (() => {
    const t = sheetTie;
    const nameBlock = (s: KoSide) => {
      if (!s.team) return <span className="text-hint italic">{placeholder(s)}</span>;
      const { primary, alias } = teamNameLines(teamById.get(s.team), locale, s.team);
      return (
        <span className="flex flex-col items-center gap-0.5">
          <span className="font-bold">{primary}</span>
          {alias && <span className="text-hint text-[11px]">{alias}</span>}
        </span>
      );
    };
    const goesTo = (takes: 'winner' | 'loser') =>
      tree.ties.find(x => (['a', 'b'] as const).some(k => x[k].from === t.number && (x[k].takes ?? 'winner') === takes));
    const win = goesTo('winner'), lose = goesTo('loser');
    return (
      <>
        <div className="fixed inset-0 bg-black/40 z-[60]" onClick={() => setOpen(null)} />
        <section role="dialog" aria-modal="true"
          className="fixed inset-x-0 bottom-0 z-[61] max-w-lg mx-auto bg-cardBg border-t border-bdr rounded-t-2xl p-4 pb-[calc(1.25rem+env(safe-area-inset-bottom))] space-y-3">
          <div>
            <h2 className="font-extrabold text-base">{isAr ? 'مباراة' : 'Match'} {t.number} · {tieRound(t)}</h2>
            {t.legs === 2 && <p className="text-hint text-xs">{isAr ? 'ذهاب وإياب' : 'Two legs'}</p>}
          </div>
          <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2 text-center text-sm">
            {nameBlock(t.a)}
            <span className="text-aqua font-extrabold text-xl whitespace-nowrap">
              {t.score ? `${t.score.a} – ${t.score.b}` : '–'}
              {t.score?.aPens != null && (
                <span className="block text-[11px] text-hint font-bold">{isAr ? 'ترجيح' : 'Pens'} {t.score.aPens} – {t.score.bPens}</span>
              )}
            </span>
            {nameBlock(t.b)}
          </div>
          {t.matches.length > 0 && (
            <ul className="space-y-1.5">
              {t.matches.map(mm => {
                const m = matchById.get(mm.id);
                if (!m) return null;
                const leg = t.legs === 2 ? (mm.leg === 1 ? (isAr ? 'الذهاب' : 'First leg') : (isAr ? 'الإياب' : 'Second leg')) : (isAr ? 'المباراة' : 'Match');
                const score = m.homeScore != null && m.awayScore != null ? `${m.homeScore}–${m.awayScore}` : '';
                return (
                  <li key={mm.id}>
                    <EntityLink entity="match" id={mm.id}
                      className="flex items-center gap-2 bg-darkBg/60 border border-bdr rounded-lg px-3 py-2 text-xs">
                      <span className="font-bold text-teal">{leg}</span>
                      <span className="flex-1 min-w-0 truncate">
                        {shortName(m.homeTeamId)} {score || (isAr ? 'ضد' : 'v')} {shortName(m.awayTeamId)}
                      </span>
                      <span className="text-hint whitespace-nowrap">{m.date || (isAr ? 'غير محدد' : 'TBD')}</span>
                      <span className="text-aqua">‹</span>
                    </EntityLink>
                  </li>
                );
              })}
            </ul>
          )}
          <dl className="text-xs space-y-1.5">
            {t.winner && <div className="flex justify-between gap-3"><dt className="text-hint">{isAr ? 'المتأهل' : 'Through'}</dt><dd className="font-bold">{fullName(t.winner)}</dd></div>}
            <div className="flex justify-between gap-3">
              <dt className="text-hint">{isAr ? 'يذهب الفائز إلى' : 'Winner goes to'}</dt>
              <dd className="font-bold">{win ? `${isAr ? 'مباراة' : 'Match'} ${win.number} (${tieRound(win)})` : t.thirdPlace ? (isAr ? 'المركز الثالث' : 'Third place') : (isAr ? 'اللقب' : 'The title')}</dd>
            </div>
            {lose && (
              <div className="flex justify-between gap-3">
                <dt className="text-hint">{isAr ? 'يذهب الخاسر إلى' : 'Loser goes to'}</dt>
                <dd className="font-bold">{isAr ? 'مباراة' : 'Match'} {lose.number} ({tieRound(lose)})</dd>
              </div>
            )}
          </dl>
          <div className="flex flex-wrap gap-2">
            {(['a', 'b'] as const).map(k => t[k].team).filter((x): x is string => !!x).map(id => (
              <button key={id} onClick={() => { setOpen(null); onTrack(id); window.scrollTo({ top: 0, behavior: 'smooth' }); }}
                className="flex-1 border border-gold bg-gold/10 rounded-lg px-3 py-2 text-xs font-bold">
                {isAr ? 'تتبّع طريق' : 'Follow'} {shortName(id)}
              </button>
            ))}
          </div>
          <button onClick={() => setOpen(null)} className="w-full border border-bdr rounded-lg py-2 text-sm font-bold">
            {isAr ? 'إغلاق' : 'Close'}
          </button>
        </section>
      </>
    );
  })();

  // Without a single final yet (the admin is still drawing), list the rounds.
  const fallback = !layout && (
    <div className="space-y-4">
      {[...new Set(tree.ties.map(t => (t.thirdPlace ? 0 : t.round)))].sort((a, b) => (a || 99) - (b || 99)).map(r => (
        <section key={r} className="space-y-2">
          <h3 className="text-teal text-xs font-bold">{roundName(r)}</h3>
          <div className="grid grid-cols-2 gap-2">
            {tree.ties.filter(t => (t.thirdPlace ? 0 : t.round) === r).sort((a, b) => a.slot - b.slot)
              .map(t => <div key={t.number} className="relative h-[60px]">{box({ tie: t, x: 0, y: 0, w: 0, h: BH })}</div>)}
          </div>
        </section>
      ))}
    </div>
  );

  return (
    <div className="p-4 space-y-3">
      {stagePicker}
      <label className="flex items-center gap-2 text-xs font-bold text-hint">
        {isAr ? 'تتبّع فريق' : 'Follow a team'}
        <select value={trackId ?? ''} onChange={e => onTrack(e.target.value || null)}
          className="flex-1 min-w-0 bg-cardBg border border-bdr rounded-lg px-2 py-2 text-text text-xs font-bold">
          <option value="">{isAr ? '— اختر فريقًا لترى طريقه —' : '— pick a team to see its road —'}</option>
          {inTree.map(id => <option key={id} value={id}>{fullName(id)}</option>)}
        </select>
      </label>
      {roadCard}
      <div ref={wrap} className="overflow-x-auto" dir="rtl">
        {layout ? (
          <div className="relative mx-auto" style={{ width: layout.width, height: layout.height }}>
            <svg width={layout.width} height={layout.height} className="absolute inset-0 overflow-visible pointer-events-none" aria-hidden>
              {lines()}
            </svg>
            {layout.labels.map((l, i) => (
              <div key={i} className={`absolute inset-x-0 text-center text-[10px] font-bold ${l.final ? 'text-gold' : 'text-hint'}`} style={{ top: l.y }}>
                <span className="bg-darkBg px-2">{l.text}</span>
              </div>
            ))}
            {[...layout.boxes.values()].map(box)}
          </div>
        ) : fallback}
      </div>
      {sheet}
    </div>
  );
}
