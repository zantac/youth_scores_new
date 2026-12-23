import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../../../core/constants/app_colors.dart';
import '../../../core/models/competition_data_model.dart';
import '../../../core/providers/app_provider.dart';
import '../../../core/utils/share_image.dart' show ShareColors;
import '../../../widgets/common/cached_logo.dart';
import '../../match/match_detail_screen.dart';

// The «الأدوار الإقصائية» tab: a knockout stage's tree, drawn for a phone held
// upright. The final sits in the middle; one half of the tree is above it and
// flows down into it, the other half is below and flows up. Tapping a match
// opens its details; «تتبّع فريق» lights up a team's road and names who it could
// meet in each round. The server works out who went through
// (services/knockout), so this only draws. Mirrors web KnockoutTab.tsx — keep
// the layout rules in step with it.

const double _bh = 60; // box height
const double _fh = 70; // the final's box height
const double _rowGap = 44; // room for the connectors between rows
const double _labelH = 16; // round name above each row
const double _minBw = 76; // narrower than this and names become unreadable

const _hues = [190, 20, 140, 280, 340, 45, 100, 230, 0, 165, 300, 60];
Color _hue(String s) {
  var h = 7;
  for (final c in s.codeUnits) {
    h = (h * 31 + c) & 0xFFFFFFFF;
  }
  return HSLColor.fromAHSL(1, _hues[h % _hues.length].toDouble(), .55, .42).toColor();
}

Color get _gold => ShareColors.gold;

// ── layout ────────────────────────────────────────────────────────────────────

class KoBox {
  final KoTie tie;
  final double x, y, w, h;
  const KoBox(this.tie, this.x, this.y, this.w, this.h);
  bool get isFinal => h == _fh;
}

class KoLabel {
  final double y;
  final String text;
  final bool isFinal;
  const KoLabel(this.y, this.text, this.isFinal);
}

class KoLayout {
  final Map<int, KoBox> boxes;
  final List<KoLabel> labels;
  final double width, height;
  const KoLayout(this.boxes, this.labels, this.width, this.height);
}

/// Positions for every box, or null when the tree has no single final yet (the
/// tab then lists the rounds instead). x runs left to right; side a of each
/// tie is drawn to the right, as the tree reads right to left.
@visibleForTesting
KoLayout? buildKnockoutLayout(KoTree tree, double avail, String Function(int) roundName) {
  final main = tree.ties.where((t) => !t.thirdPlace).toList();
  if (main.isEmpty) return null;
  final byNum = {for (final t in tree.ties) t.number: t};
  final last = main.map((t) => t.round).reduce(math.max);
  final finals = main.where((t) => t.round == last).toList();
  if (finals.length != 1) return null;
  final fin = finals.first;

  KoTie? feeder(KoSide s) => s.from != null && !s.loser ? byNum[s.from] : null;
  List<KoTie> kids(KoTie t) =>
      [feeder(t.a), feeder(t.b)].whereType<KoTie>().where((x) => !x.thirdPlace).toList();

  // Which half each tie is in (true = top), and a top-to-bottom order.
  final half = <int, bool>{};
  final order = <int, int>{};
  var n = 0;
  void visit(KoTie t, bool top) {
    if (half.containsKey(t.number) || t.number == fin.number) return;
    half[t.number] = top;
    order[t.number] = n++;
    for (final k in kids(t)) {
      visit(k, top);
    }
  }

  final fa = feeder(fin.a), fb = feeder(fin.b);
  if (fa != null) visit(fa, true);
  if (fb != null) visit(fb, false);
  final sorted = [...main]
    ..sort((x, y) => x.round != y.round ? x.round - y.round : x.slot - y.slot);
  for (final t in sorted) {
    if (t.number != fin.number && !half.containsKey(t.number)) {
      half[t.number] = false;
      order[t.number] = n++;
    }
  }
  final parentOf = <int, KoTie>{};
  for (final t in main) {
    for (final k in kids(t)) {
      parentOf[k.number] = t;
    }
  }

  List<KoTie> row(bool top, int r) =>
      main.where((t) => half[t.number] == top && t.round == r).toList()
        ..sort((x, y) => order[x.number]! - order[y.number]!);
  List<int> rounds(bool top) =>
      main.where((t) => half[t.number] == top).map((t) => t.round).toSet().toList()..sort();

  var cols = 2;
  for (final top in const [true, false]) {
    for (final r in rounds(top)) {
      cols = math.max(cols, row(top, r).length);
    }
  }
  final gap = avail < 480 ? 5.0 : 10.0;
  final bw = math.max(_minBw, (avail - gap * (cols - 1)) / cols);
  var width = math.max(avail, cols * bw + (cols - 1) * gap);
  final step = bw + gap;
  final x = <int, double>{}; // box centres

  // Keep a row's boxes in order and apart; the tree runs right to left.
  void settle(List<KoTie> ties, double Function(KoTie) want) {
    var prev = double.infinity;
    for (final t in ties) {
      final v = math.min(want(t), prev - step);
      x[t.number] = v;
      prev = v;
    }
    final lo = ties.map((t) => x[t.number]!).reduce(math.min) - bw / 2;
    if (lo < 0) {
      for (final t in ties) {
        x[t.number] = x[t.number]! - lo;
      }
    }
  }

  for (final top in const [true, false]) {
    final rs = rounds(top);
    if (rs.isEmpty) continue;
    // The fullest row is spread evenly; later rounds sit between their
    // feeders, earlier ones under (or over) the match they feed.
    var anchor = rs.first;
    for (final r in rs) {
      if (row(top, r).length > row(top, anchor).length) anchor = r;
    }
    final a = row(top, anchor);
    final right = width / 2 + (a.length * step - gap) / 2;
    for (var i = 0; i < a.length; i++) {
      x[a[i].number] = right - i * step - bw / 2;
    }
    for (final r in rs.where((r) => r > anchor)) {
      settle(row(top, r), (t) {
        final ks = kids(t).where((k) => x.containsKey(k.number)).toList();
        return ks.isEmpty
            ? width / 2
            : ks.fold<double>(0, (s, k) => s + x[k.number]!) / ks.length;
      });
    }
    for (final r in rs.where((r) => r < anchor).toList().reversed) {
      settle(row(top, r), (t) {
        final p = parentOf[t.number];
        if (p == null || !x.containsKey(p.number)) return width / 2;
        final sibs = kids(p).where((k) => k.round == r).toList();
        if (sibs.length < 2) return x[p.number]!;
        return x[p.number]! + (sibs.first.number == t.number ? step / 2 : -step / 2);
      });
    }
  }
  final fw = math.min(bw * 1.6, 260.0);
  final fx = fa != null && fb != null && x.containsKey(fa.number) && x.containsKey(fb.number)
      ? (x[fa.number]! + x[fb.number]!) / 2
      : width / 2;
  x[fin.number] = fx;
  final thirds = tree.ties.where((t) => t.thirdPlace);
  final third = thirds.isEmpty ? null : thirds.first;
  if (third != null) {
    var tx = fx - fw / 2 - gap - bw / 2;
    if (tx < bw / 2) tx = fx + fw / 2 + gap + bw / 2;
    x[third.number] = tx;
  }
  // Wider than the screen only if a row really needs it (then it scrolls).
  width = math.max(width, fx + fw / 2);
  x.forEach((no, v) {
    if (no != fin.number) width = math.max(width, v + bw / 2);
  });

  // Rows: the top half from its first round down, the final, then the bottom
  // half from the semi-final down to its first round.
  final boxes = <int, KoBox>{};
  final labels = <KoLabel>[];
  var y = 0.0;
  void putRow(List<KoTie> ties, String text, [bool isFinal = false]) {
    if (ties.isEmpty) return;
    labels.add(KoLabel(y, text, isFinal));
    y += _labelH;
    for (final t in ties) {
      final w = isFinal ? fw : bw;
      boxes[t.number] = KoBox(t, x[t.number]! - w / 2, y, w, isFinal ? _fh : _bh);
    }
    if (isFinal && third != null) {
      boxes[third.number] =
          KoBox(third, x[third.number]! - bw / 2, y + (_fh - _bh) / 2, bw, _bh);
    }
    y += (isFinal ? _fh : _bh) + _rowGap;
  }

  for (final r in rounds(true)) {
    putRow(row(true, r), roundName(r));
  }
  putRow([fin], roundName(last), true);
  for (final r in rounds(false).reversed) {
    putRow(row(false, r), roundName(r));
  }
  return KoLayout(boxes, labels, width, y - _rowGap + 4);
}

// ── a team's road ─────────────────────────────────────────────────────────────

enum KoStatus { won, out, open }

class KoStep {
  final KoTie tie;
  final bool mineA;
  final KoStatus status;
  final int? from;
  final bool viaLose;
  const KoStep(this.tie, this.mineA, this.status, this.from, this.viaLose);
}

@visibleForTesting
List<KoStep> knockoutRoad(KoTree tree, String team) {
  final ties = tree.ties;
  KoTie? next(int num, bool loser) {
    for (final t in ties) {
      for (final s in [t.a, t.b]) {
        if (s.from == num && s.loser == loser) return t;
      }
    }
    return null;
  }

  KoTie? cur;
  for (final t in ties) {
    if ((t.a.from == null && t.a.team == team) || (t.b.from == null && t.b.team == team)) {
      cur = t;
      break;
    }
  }
  final steps = <KoStep>[];
  int? from;
  var viaLose = false;
  ({KoTie tie, int from})? alt;
  for (var guard = 0; cur != null && guard < 20; guard++) {
    final t = cur;
    final mineA = from == null
        ? (t.a.from == null && t.a.team == team)
        : (t.a.from == from && t.a.loser == viaLose);
    final status = t.winner == null ? KoStatus.open : t.winner == team ? KoStatus.won : KoStatus.out;
    steps.add(KoStep(t, mineA, status, from, viaLose));
    final lose = next(t.number, true);
    if (status == KoStatus.open && lose != null) alt = (tie: lose, from: t.number);
    if (status == KoStatus.out) {
      if (lose == null) break;
      from = t.number;
      cur = lose;
      viaLose = true;
      continue;
    }
    from = t.number;
    cur = next(t.number, false);
    viaLose = false;
  }
  if (alt != null) {
    final t = alt.tie;
    steps.add(KoStep(t, t.a.from == alt.from, KoStatus.open, alt.from, true));
  }
  return steps;
}

/// Every team that could still come out of a side.
List<String> _teamsUnder(KoTree tree, KoSide s, [int depth = 0]) {
  if (s.team != null) return [s.team!];
  if (s.from == null || depth > 20) return const [];
  final src = tree.ties.where((t) => t.number == s.from);
  if (src.isEmpty) return const [];
  return [
    ..._teamsUnder(tree, src.first.a, depth + 1),
    ..._teamsUnder(tree, src.first.b, depth + 1),
  ];
}

// ── the tab ───────────────────────────────────────────────────────────────────

class KnockoutTab extends StatefulWidget {
  /// The team whose road to light up on open (from its team page or a link).
  final String? initialTrack;
  const KnockoutTab({super.key, this.initialTrack});

  @override
  State<KnockoutTab> createState() => _KnockoutTabState();
}

class _KnockoutTabState extends State<KnockoutTab> with AutomaticKeepAliveClientMixin {
  String? _stageId;
  String? _track;
  final _scroll = ScrollController();
  final _finalKey = GlobalKey();
  bool _centred = false;

  // Cached layout: rebuilt only when the tree, width or language changes.
  KoTree? _lTree;
  double _lAvail = -1;
  String _lLocale = '';
  KoLayout? _layout;

  @override
  bool get wantKeepAlive => true;

  @override
  void initState() {
    super.initState();
    _track = widget.initialTrack;
  }

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final p = context.watch<AppProvider>();
    final comp = p.competition;
    final trees = comp?.knockout ?? const <KoTree>[];
    if (comp == null || trees.isEmpty) return const SizedBox.shrink();
    final isAr = p.isAr;
    final locale = p.locale;

    final tree = trees.where((t) => t.stageId == _stageId).firstOrNull ??
        (_track != null ? trees.where((t) => t.hasTeam(_track!)).firstOrNull : null) ??
        trees.last;

    String fullName(String? id) =>
        id == null ? '' : (p.teamById(id)?.nameLines(locale).primary ?? id);
    String shortName(String? id) =>
        id == null ? '' : (p.teamById(id)?.getShortName(locale) ?? id);
    String roundName(int r) => pickLocale(tree.roundNames[r], locale);
    String tieRound(KoTie t) => roundName(t.thirdPlace ? 0 : t.round);
    String placeholder(KoSide s) => s.from != null
        ? '${s.loser ? (isAr ? 'خاسر' : 'Loser') : (isAr ? 'فائز' : 'Winner')} ${isAr ? 'م' : 'M'} ${s.from}'
        : (isAr ? 'لم يُحدد' : 'TBD');

    final inTree = <String>{
      for (final t in tree.ties)
        for (final s in [t.a, t.b])
          if (s.from == null && s.team != null) s.team!,
    }.toList()
      ..sort((a, b) => fullName(a).compareTo(fullName(b)));
    final trackId = _track != null && inTree.contains(_track) ? _track : null;
    final road = trackId != null ? knockoutRoad(tree, trackId) : null;
    final onRoad = {for (final s in road ?? const <KoStep>[]) s.tie.number};
    final matchById = {for (final m in comp.matches) m.id: m};

    void openSheet(KoTie t) => _showDetails(
          context, tree, t,
          isAr: isAr, fullName: fullName, shortName: shortName,
          tieRound: tieRound, placeholder: placeholder, matchById: matchById,
          locale: locale,
          onTrack: (id) {
            setState(() => _track = id);
            if (_scroll.hasClients) {
              _scroll.animateTo(0,
                  duration: const Duration(milliseconds: 300), curve: Curves.easeOut);
            }
          },
        );

    // ── one side of a box ──
    Widget sideRow(KoTie t, bool isA) {
      final s = t.side(isA);
      final id = s.team;
      final score = t.score == null ? null : (isA ? t.score!.a : t.score!.b);
      final pens = t.score == null ? null : (isA ? t.score!.aPens : t.score!.bPens);
      final won = id != null && t.winner == id;
      final lost = id != null && t.winner != null && t.winner != id;
      final me = id != null && id == trackId;
      final color = me ? _gold : won ? AppColors.aqua : AppColors.white;
      final bold = me || won ? FontWeight.w800 : FontWeight.w500;
      final name = id != null ? shortName(id) : placeholder(s);
      final logo = id != null ? p.teamById(id)?.logo : null;
      return Opacity(
        opacity: lost ? .55 : 1,
        child: Row(children: [
          if (logo != null && logo.startsWith('http'))
            CachedLogo(url: logo, size: 16, borderRadius: 8)
          else
            Container(
              width: 16,
              height: 16,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: id != null ? _hue(id) : AppColors.border),
              child: Text(id != null && name.isNotEmpty ? name.characters.first : '؟',
                  style: const TextStyle(
                      color: Colors.white, fontSize: 9, fontWeight: FontWeight.w800, height: 1)),
            ),
          const SizedBox(width: 4),
          Expanded(
            child: Text(name,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                    fontSize: 11,
                    height: 1.2,
                    color: id == null ? AppColors.hint : color,
                    fontStyle: id == null ? FontStyle.italic : null,
                    fontWeight: bold)),
          ),
          if (pens != null)
            Text('($pens)', style: TextStyle(fontSize: 9, color: AppColors.hint)),
          SizedBox(
            width: 14,
            child: Text(score?.toString() ?? '',
                textAlign: TextAlign.center,
                style: TextStyle(fontSize: 11, fontWeight: FontWeight.w800, color: color)),
          ),
        ]),
      );
    }

    String meta(KoTie t) {
      if (t.thirdPlace) return isAr ? 'المركز الثالث' : '3rd place';
      if (t.legs == 2) return isAr ? 'ذهاب وإياب' : 'Two legs';
      final m = t.matches.isEmpty ? null : matchById[t.matches.first.id];
      final d = m?.date ?? '';
      return d.length >= 10 ? '${d.substring(8, 10)}/${d.substring(5, 7)}' : '';
    }

    Widget box(KoTie t, {required bool isFinal, Key? key}) {
      final lit = trackId != null && onRoad.contains(t.number);
      final dim = trackId != null && !lit;
      final borderColor = lit || isFinal ? _gold : AppColors.border;
      return Opacity(
        key: key,
        opacity: dim ? .3 : 1,
        child: Material(
          color: Colors.transparent,
          child: InkWell(
            borderRadius: BorderRadius.circular(8),
            onTap: () => openSheet(t),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 4),
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(8),
                gradient: LinearGradient(
                    begin: Alignment.topCenter,
                    end: Alignment.bottomCenter,
                    colors: [AppColors.cardBg, AppColors.cardGradientEnd]),
                // Flutter has no dashed border; the third-place box is told
                // apart by its dashed connectors and its «المركز الثالث» label.
                border: Border.all(color: borderColor, width: lit ? 2 : isFinal ? 1.5 : 1),
              ),
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Row(children: [
                    Text('${isAr ? 'م' : 'M'} ${t.number}',
                        style: TextStyle(
                            fontSize: 9,
                            height: 1.2,
                            fontWeight: FontWeight.w800,
                            color: isFinal ? _gold : AppColors.aqua)),
                    const SizedBox(width: 4),
                    Expanded(
                      child: Text(meta(t),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          textAlign: TextAlign.end,
                          style: TextStyle(
                              fontSize: 9, height: 1.2, color: AppColors.hint, fontWeight: FontWeight.bold)),
                    ),
                  ]),
                  const SizedBox(height: 2),
                  sideRow(t, true),
                  const SizedBox(height: 2),
                  sideRow(t, false),
                ],
              ),
            ),
          ),
        ),
      );
    }

    // ── the road card ──
    Widget roadCard(List<KoStep> road, String trackId) {
      String names(List<String> ids) => ids.length == 1
          ? fullName(ids.first)
          : ids.length <= 3
              ? ids.map(fullName).join(isAr ? ' أو ' : ' or ')
              : isAr
                  ? 'أحد ${ids.length} فرق (${ids.take(2).map(fullName).join('، ')}…)'
                  : 'one of ${ids.length} teams (${ids.take(2).map(fullName).join(', ')}…)';
      var reached = true;
      final rows = <Widget>[];
      for (var i = 0; i < road.length; i++) {
        final st = road[i];
        final t = st.tie;
        if (i > 0) {
          final pr = road[i - 1];
          reached = reached &&
              st.from == pr.tie.number &&
              (pr.status == KoStatus.won || (st.viaLose && pr.status == KoStatus.out));
        }
        final opp = t.side(!st.mineA);
        final oppIds = _teamsUnder(tree, opp);
        final oppLabel = opp.team != null || oppIds.length <= 1
            ? (oppIds.isEmpty ? placeholder(opp) : names(oppIds))
            : '${names(oppIds)} · ${placeholder(opp)}';
        var sc = '';
        final s = t.score;
        if (s != null) {
          sc = st.mineA ? '${s.a}–${s.b}' : '${s.b}–${s.a}';
          if (s.aPens != null) {
            sc += ' (${isAr ? 'ترجيح' : 'pens'} '
                '${st.mineA ? '${s.aPens}–${s.bPens}' : '${s.bPens}–${s.aPens}'})';
          }
        }
        final isFinal = !t.thirdPlace &&
            !tree.ties.any((x) => [x.a, x.b].any((k) => k.from == t.number && !k.loser));
        String note;
        Color c;
        var w = FontWeight.bold;
        if (st.status == KoStatus.won) {
          note = isFinal
              ? (isAr ? 'بطل البطولة · $sc' : 'Champion · $sc')
              : t.thirdPlace
                  ? (isAr ? 'المركز الثالث · $sc' : 'Third place · $sc')
                  : (isAr ? 'فاز $sc وتأهّل' : 'Won $sc, through');
          c = AppColors.aqua;
        } else if (st.status == KoStatus.out) {
          final toThird = tree.ties
              .any((x) => x.thirdPlace && [x.a, x.b].any((k) => k.from == t.number));
          note = t.thirdPlace
              ? (isAr ? 'المركز الرابع · $sc' : 'Fourth · $sc')
              : toThird
                  ? (isAr ? 'خسر $sc · يلعب على المركز الثالث' : 'Lost $sc · plays for third')
                  : (isAr ? 'خرج من البطولة · $sc' : 'Knocked out · $sc');
          c = _gold;
        } else if (reached) {
          note = isAr ? 'المباراة القادمة' : 'Next match';
          c = AppColors.white;
        } else {
          note = isAr
              ? 'إذا ${st.viaLose ? 'خسر' : 'فاز'} في م ${st.from}'
              : 'If it ${st.viaLose ? 'loses' : 'wins'} M ${st.from}';
          c = AppColors.hint;
          w = FontWeight.normal;
        }
        rows.add(Opacity(
          opacity: reached || st.status != KoStatus.open ? 1 : .8,
          child: Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              SizedBox(
                width: 88,
                child: InkWell(
                  onTap: () => openSheet(t),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(tieRound(t),
                        style: TextStyle(
                            fontSize: 12, fontWeight: FontWeight.w800, color: AppColors.white)),
                    Text('${isAr ? 'م' : 'M'} ${t.number}',
                        style: TextStyle(fontSize: 10, color: AppColors.hint)),
                  ]),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('${isAr ? 'ضد' : 'vs'} $oppLabel',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                          fontSize: 12, fontWeight: FontWeight.w600, color: AppColors.white)),
                  Text(note, style: TextStyle(fontSize: 11, color: c, fontWeight: w)),
                ]),
              ),
            ]),
          ),
        ));
      }
      return Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: AppColors.cardBg,
          border: Border.all(color: _gold),
          borderRadius: BorderRadius.circular(12),
        ),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(
              child: Text('${isAr ? 'طريق' : 'Road of'} ${fullName(trackId)}',
                  style: TextStyle(color: _gold, fontWeight: FontWeight.w800, fontSize: 14)),
            ),
            TextButton(
              onPressed: () => setState(() => _track = null),
              child: Text(isAr ? 'إخفاء' : 'Hide',
                  style: TextStyle(color: AppColors.hint, fontSize: 12)),
            ),
          ]),
          ...rows,
        ]),
      );
    }

    return LayoutBuilder(builder: (context, cons) {
      final avail = math.min(cons.maxWidth - 32, 780.0);
      if (!identical(_lTree, tree) || _lAvail != avail || _lLocale != locale) {
        _lTree = tree;
        _lAvail = avail;
        _lLocale = locale;
        _layout = buildKnockoutLayout(tree, avail, roundName);
      }
      final layout = _layout;

      // Open on the final, in the middle of the screen.
      if (layout != null && !_centred && trackId == null) {
        _centred = true;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          final ctx = _finalKey.currentContext;
          if (ctx != null) {
            Scrollable.ensureVisible(ctx, alignment: .5);
          }
        });
      }

      final ambient = Directionality.of(context);
      Widget tree0;
      if (layout != null) {
        tree0 = SizedBox(
          width: layout.width,
          height: layout.height,
          child: Stack(clipBehavior: Clip.none, children: [
            Positioned.fill(
              child: CustomPaint(
                painter: _Lines(
                  layout: layout,
                  onRoad: onRoad,
                  tracking: trackId != null,
                  accent: AppColors.aqua,
                  gold: _gold,
                  idle: AppColors.border,
                ),
              ),
            ),
            for (final l in layout.labels)
              Positioned(
                left: 0,
                right: 0,
                top: l.y,
                child: Center(
                  child: Container(
                    color: AppColors.darkBg,
                    padding: const EdgeInsets.symmetric(horizontal: 8),
                    child: Text(l.text,
                        style: TextStyle(
                            fontSize: 10,
                            height: 1.3,
                            fontWeight: FontWeight.bold,
                            color: l.isFinal ? _gold : AppColors.hint)),
                  ),
                ),
              ),
            for (final b in layout.boxes.values)
              Positioned(
                left: b.x,
                top: b.y,
                width: b.w,
                height: b.h,
                child: Directionality(
                  textDirection: ambient,
                  child: box(b.tie,
                      isFinal: b.isFinal, key: b.isFinal ? _finalKey : null),
                ),
              ),
          ]),
        );
        // The tree reads right to left in both languages (as on the website),
        // so a wide tree starts scrolled to its right edge.
        tree0 = Directionality(
          textDirection: TextDirection.rtl,
          child: SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Padding(
              padding: EdgeInsets.symmetric(
                  horizontal: math.max(0, (cons.maxWidth - 32 - layout.width) / 2)),
              child: tree0,
            ),
          ),
        );
      } else {
        // Without a single final yet (the admin is still drawing), list the rounds.
        final rs = tree.ties.map((t) => t.thirdPlace ? 0 : t.round).toSet().toList()
          ..sort((a, b) => (a == 0 ? 99 : a) - (b == 0 ? 99 : b));
        final cellW = (avail - 8) / 2;
        tree0 = Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          for (final r in rs) ...[
            Padding(
              padding: const EdgeInsets.only(top: 12, bottom: 6),
              child: Text(roundName(r),
                  style: TextStyle(
                      color: AppColors.teal, fontSize: 12, fontWeight: FontWeight.bold)),
            ),
            Wrap(spacing: 8, runSpacing: 8, children: [
              for (final t in (tree.ties
                  .where((t) => (t.thirdPlace ? 0 : t.round) == r)
                  .toList()
                ..sort((a, b) => a.slot - b.slot)))
                SizedBox(width: cellW, height: _bh, child: box(t, isFinal: false)),
            ]),
          ],
        ]);
      }

      return ListView(
        controller: _scroll,
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        children: [
          if (trees.length > 1) ...[
            SizedBox(
              height: 36,
              child: ListView(
                scrollDirection: Axis.horizontal,
                children: [
                  for (final t in trees)
                    Padding(
                      padding: const EdgeInsetsDirectional.only(end: 8),
                      child: ChoiceChip(
                        label: Text(
                          pickLocale(comp.stages.where((s) => s.id == t.stageId).firstOrNull?.name,
                              locale, isAr ? 'الأدوار الإقصائية' : 'Knockout'),
                          style: const TextStyle(fontSize: 12, fontWeight: FontWeight.bold),
                        ),
                        selected: identical(t, tree),
                        onSelected: (_) => setState(() {
                          _stageId = t.stageId;
                          _centred = false;
                        }),
                      ),
                    ),
                ],
              ),
            ),
            const SizedBox(height: 10),
          ],
          Row(children: [
            Text(isAr ? 'تتبّع فريق' : 'Follow a team',
                style: TextStyle(color: AppColors.hint, fontSize: 12, fontWeight: FontWeight.bold)),
            const SizedBox(width: 8),
            Expanded(
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 8),
                decoration: BoxDecoration(
                  color: AppColors.cardBg,
                  border: Border.all(color: AppColors.border),
                  borderRadius: BorderRadius.circular(8),
                ),
                child: DropdownButtonHideUnderline(
                  child: DropdownButton<String>(
                    isExpanded: true,
                    value: trackId ?? '',
                    dropdownColor: AppColors.cardBg,
                    style: TextStyle(
                        color: AppColors.white, fontSize: 12, fontWeight: FontWeight.bold),
                    items: [
                      DropdownMenuItem(
                        value: '',
                        child: Text(
                            isAr ? '— اختر فريقًا لترى طريقه —' : '— pick a team to see its road —',
                            overflow: TextOverflow.ellipsis),
                      ),
                      for (final id in inTree)
                        DropdownMenuItem(
                            value: id,
                            child: Text(fullName(id), overflow: TextOverflow.ellipsis)),
                    ],
                    onChanged: (v) => setState(() => _track = (v == null || v.isEmpty) ? null : v),
                  ),
                ),
              ),
            ),
          ]),
          if (road != null && trackId != null) ...[
            const SizedBox(height: 12),
            roadCard(road, trackId),
          ],
          const SizedBox(height: 12),
          tree0,
        ],
      );
    });
  }

  // ── the details sheet ──
  void _showDetails(
    BuildContext context,
    KoTree tree,
    KoTie t, {
    required bool isAr,
    required String locale,
    required String Function(String?) fullName,
    required String Function(String?) shortName,
    required String Function(KoTie) tieRound,
    required String Function(KoSide) placeholder,
    required Map<String, Match> matchById,
    required ValueChanged<String> onTrack,
  }) {
    final p = context.read<AppProvider>();
    KoTie? goesTo(bool loser) {
      for (final x in tree.ties) {
        if ([x.a, x.b].any((k) => k.from == t.number && k.loser == loser)) return x;
      }
      return null;
    }

    final win = goesTo(false), lose = goesTo(true);

    Widget nameBlock(KoSide s) {
      if (s.team == null) {
        return Text(placeholder(s),
            textAlign: TextAlign.center,
            style: TextStyle(color: AppColors.hint, fontStyle: FontStyle.italic, fontSize: 13));
      }
      final team = p.teamById(s.team!);
      final lines = team?.nameLines(locale);
      return Column(children: [
        Text(lines?.primary ?? s.team!,
            textAlign: TextAlign.center,
            style: TextStyle(color: AppColors.white, fontWeight: FontWeight.bold, fontSize: 13)),
        if (lines?.alias != null)
          Text(lines!.alias!,
              textAlign: TextAlign.center,
              style: TextStyle(color: AppColors.hint, fontSize: 11)),
      ]);
    }

    Widget dl(String k, String v) => Padding(
          padding: const EdgeInsets.only(top: 6),
          child: Row(children: [
            Text(k, style: TextStyle(color: AppColors.hint, fontSize: 12)),
            const SizedBox(width: 12),
            Expanded(
              child: Text(v,
                  textAlign: TextAlign.end,
                  style: TextStyle(
                      color: AppColors.white, fontSize: 12, fontWeight: FontWeight.bold)),
            ),
          ]),
        );

    final s = t.score;
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: AppColors.cardBg,
      isScrollControlled: true,
      shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(top: Radius.circular(16))),
      builder: (sheetCtx) => SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text('${isAr ? 'مباراة' : 'Match'} ${t.number} · ${tieRound(t)}',
                  style: TextStyle(
                      color: AppColors.white, fontSize: 16, fontWeight: FontWeight.w800)),
              if (t.legs == 2)
                Text(isAr ? 'ذهاب وإياب' : 'Two legs',
                    style: TextStyle(color: AppColors.hint, fontSize: 12)),
              const SizedBox(height: 12),
              Row(children: [
                Expanded(child: nameBlock(t.a)),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 8),
                  child: Column(children: [
                    Text(s == null ? '–' : '${s.a} – ${s.b}',
                        style: TextStyle(
                            color: AppColors.aqua, fontSize: 20, fontWeight: FontWeight.w800)),
                    if (s?.aPens != null)
                      Text('${isAr ? 'ترجيح' : 'Pens'} ${s!.aPens} – ${s.bPens}',
                          style: TextStyle(
                              color: AppColors.hint, fontSize: 11, fontWeight: FontWeight.bold)),
                  ]),
                ),
                Expanded(child: nameBlock(t.b)),
              ]),
              const SizedBox(height: 12),
              for (final mm in t.matches)
                if (matchById[mm.id] case final m?)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 6),
                    child: InkWell(
                      borderRadius: BorderRadius.circular(8),
                      onTap: () {
                        Navigator.pop(sheetCtx);
                        Navigator.push(context,
                            MaterialPageRoute(builder: (_) => MatchDetailScreen(matchId: mm.id)));
                      },
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                        decoration: BoxDecoration(
                          color: AppColors.darkBg.withValues(alpha: .6),
                          border: Border.all(color: AppColors.border),
                          borderRadius: BorderRadius.circular(8),
                        ),
                        child: Row(children: [
                          Text(
                              t.legs == 2
                                  ? (mm.leg == 1
                                      ? (isAr ? 'الذهاب' : 'First leg')
                                      : (isAr ? 'الإياب' : 'Second leg'))
                                  : (isAr ? 'المباراة' : 'Match'),
                              style: TextStyle(
                                  color: AppColors.teal, fontSize: 12, fontWeight: FontWeight.bold)),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Text(
                                '${shortName(m.homeTeamId)} '
                                '${m.homeScore != null && m.awayScore != null ? '${m.homeScore}–${m.awayScore}' : (isAr ? 'ضد' : 'v')} '
                                '${shortName(m.awayTeamId)}',
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(color: AppColors.white, fontSize: 12)),
                          ),
                          const SizedBox(width: 8),
                          Text(m.date.isNotEmpty ? m.date : (isAr ? 'غير محدد' : 'TBD'),
                              style: TextStyle(color: AppColors.hint, fontSize: 12)),
                          Icon(Icons.chevron_right, size: 18, color: AppColors.aqua),
                        ]),
                      ),
                    ),
                  ),
              if (t.winner != null) dl(isAr ? 'المتأهل' : 'Through', fullName(t.winner)),
              dl(
                  isAr ? 'يذهب الفائز إلى' : 'Winner goes to',
                  win != null
                      ? '${isAr ? 'مباراة' : 'Match'} ${win.number} (${tieRound(win)})'
                      : t.thirdPlace
                          ? (isAr ? 'المركز الثالث' : 'Third place')
                          : (isAr ? 'اللقب' : 'The title')),
              if (lose != null)
                dl(isAr ? 'يذهب الخاسر إلى' : 'Loser goes to',
                    '${isAr ? 'مباراة' : 'Match'} ${lose.number} (${tieRound(lose)})'),
              const SizedBox(height: 12),
              Row(children: [
                for (final id in [t.a.team, t.b.team].whereType<String>())
                  Expanded(
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 4),
                      child: OutlinedButton(
                        style: OutlinedButton.styleFrom(
                          side: BorderSide(color: _gold),
                          backgroundColor: _gold.withValues(alpha: .1),
                          foregroundColor: AppColors.white,
                        ),
                        onPressed: () {
                          Navigator.pop(sheetCtx);
                          onTrack(id);
                        },
                        child: Text('${isAr ? 'تتبّع طريق' : 'Follow'} ${shortName(id)}',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(fontSize: 12, fontWeight: FontWeight.bold)),
                      ),
                    ),
                  ),
              ]),
              const SizedBox(height: 8),
              OutlinedButton(
                style: OutlinedButton.styleFrom(
                    side: BorderSide(color: AppColors.border), foregroundColor: AppColors.white),
                onPressed: () => Navigator.pop(sheetCtx),
                child: Text(isAr ? 'إغلاق' : 'Close'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

// ── connectors ────────────────────────────────────────────────────────────────

class _Lines extends CustomPainter {
  final KoLayout layout;
  final Set<int> onRoad;
  final bool tracking;
  final Color accent, gold, idle;
  _Lines({
    required this.layout,
    required this.onRoad,
    required this.tracking,
    required this.accent,
    required this.gold,
    required this.idle,
  });

  @override
  void paint(Canvas canvas, Size size) {
    for (final parent in layout.boxes.values) {
      for (final s in [parent.tie.a, parent.tie.b]) {
        if (s.from == null) continue;
        final child = layout.boxes[s.from];
        if (child == null) continue;
        final mine = onRoad.contains(child.tie.number) && onRoad.contains(parent.tie.number);
        final lit = s.team != null;
        final paint = Paint()
          ..style = PaintingStyle.stroke
          ..color = mine ? gold : (lit && !tracking ? accent : idle)
          ..strokeWidth = mine ? 2.6 : (lit && !tracking ? 2 : 1.4);
        final cx = child.x + child.w / 2, px = parent.x + parent.w / 2;
        if (s.loser) {
          // Dashed, from the side of the semi-final across to the third-place box.
          final y1 = child.y + child.h / 2;
          final y2 = child.y < parent.y ? parent.y : parent.y + parent.h;
          final x1 = px < cx ? child.x : child.x + child.w;
          paint.strokeWidth = mine ? 2.4 : 1.4;
          _dashed(canvas, Offset(x1, y1), Offset(px, y1), paint);
          _dashed(canvas, Offset(px, y1), Offset(px, y2), paint);
          continue;
        }
        final childBelow = child.y > parent.y;
        final y1 = childBelow ? child.y : child.y + child.h;
        final y2 = childBelow ? parent.y + parent.h : parent.y;
        final mid = (y1 + y2) / 2;
        canvas.drawPath(
            Path()
              ..moveTo(cx, y1)
              ..lineTo(cx, mid)
              ..lineTo(px, mid)
              ..lineTo(px, y2),
            paint);
      }
    }
  }

  void _dashed(Canvas c, Offset a, Offset b, Paint p) {
    final len = (b - a).distance;
    if (len == 0) return;
    final dir = (b - a) / len;
    for (var d = 0.0; d < len; d += 8) {
      c.drawLine(a + dir * d, a + dir * math.min(d + 4, len), p);
    }
  }

  @override
  bool shouldRepaint(_Lines old) =>
      old.layout != layout ||
      old.tracking != tracking ||
      old.onRoad.length != onRoad.length ||
      !old.onRoad.containsAll(onRoad) ||
      old.accent != accent;
}

/// The knockout tree on a page of its own, opened from a team's page
/// («طريقه في الأدوار الإقصائية») with that team's road lit up.
class KnockoutRoadScreen extends StatelessWidget {
  final String teamId;
  const KnockoutRoadScreen({super.key, required this.teamId});

  @override
  Widget build(BuildContext context) {
    final isAr = context.select<AppProvider, bool>((p) => p.isAr);
    return Scaffold(
      appBar: AppBar(
        title: Text(isAr ? 'الأدوار الإقصائية' : 'Knockout',
            style: const TextStyle(fontSize: 15)),
      ),
      body: KnockoutTab(initialTrack: teamId),
    );
  }
}
