import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:youthscores/core/models/competition_data_model.dart';
import 'package:youthscores/screens/competition/tabs/knockout_tab.dart';

// The knockout tree's layout and a team's road (knockout_tab.dart), checked on
// the real tree of competition 110 (17 one-leg ties: R32 1-2, R16 3-10, QF
// 11-14, SF 15-16, final 17) and on made-up ones. Mirrors the checks the web
// layout was run through.

const _comp110 = r'''{"rounds":[{"round":1,"name":{"ar":"R1","en":"R1"}},{"round":2,"name":{"ar":"R2","en":"R2"}},{"round":3,"name":{"ar":"R3","en":"R3"}},{"round":4,"name":{"ar":"R4","en":"R4"}},{"round":5,"name":{"ar":"R5","en":"R5"}}],"stage_id":"130","ties":[{"a":{"team":"1782","team_id":"1782"},"b":{"team":"1805","team_id":"1805"},"legs":1,"matches":[],"number":1,"round":1,"score":null,"slot":0,"third_place":false,"winner":null},{"a":{"team":"1745","team_id":"1745"},"b":{"team":"1946","team_id":"1946"},"legs":1,"matches":[],"number":2,"round":1,"score":null,"slot":1,"third_place":false,"winner":null},{"a":{"team":"1786","team_id":"1786"},"b":{"team":"1789","team_id":"1789"},"legs":1,"matches":[],"number":3,"round":2,"score":null,"slot":0,"third_place":false,"winner":null},{"a":{"team":"1739","team_id":"1739"},"b":{"team":"1756","team_id":"1756"},"legs":1,"matches":[],"number":4,"round":2,"score":null,"slot":1,"third_place":false,"winner":null},{"a":{"team":"1715","team_id":"1715"},"b":{"team":"1723","team_id":"1723"},"legs":1,"matches":[],"number":5,"round":2,"score":null,"slot":2,"third_place":false,"winner":null},{"a":{"team":"1753","team_id":"1753"},"b":{"team":"1704","team_id":"1704"},"legs":1,"matches":[],"number":6,"round":2,"score":null,"slot":3,"third_place":false,"winner":null},{"a":{"team":"1798","team_id":"1798"},"b":{"from":1,"takes":"winner","team":null},"legs":1,"matches":[],"number":7,"round":2,"score":null,"slot":4,"third_place":false,"winner":null},{"a":{"team":"1692","team_id":"1692"},"b":{"team":"1774","team_id":"1774"},"legs":1,"matches":[],"number":8,"round":2,"score":null,"slot":5,"third_place":false,"winner":null},{"a":{"team":"1727","team_id":"1727"},"b":{"from":2,"takes":"winner","team":null},"legs":1,"matches":[],"number":9,"round":2,"score":null,"slot":6,"third_place":false,"winner":null},{"a":{"team":"1762","team_id":"1762"},"b":{"team":"1770","team_id":"1770"},"legs":1,"matches":[],"number":10,"round":2,"score":null,"slot":7,"third_place":false,"winner":null},{"a":{"from":3,"takes":"winner","team":null},"b":{"from":4,"takes":"winner","team":null},"legs":1,"matches":[],"number":11,"round":3,"score":null,"slot":0,"third_place":false,"winner":null},{"a":{"from":5,"takes":"winner","team":null},"b":{"from":6,"takes":"winner","team":null},"legs":1,"matches":[],"number":12,"round":3,"score":null,"slot":1,"third_place":false,"winner":null},{"a":{"from":7,"takes":"winner","team":null},"b":{"from":8,"takes":"winner","team":null},"legs":1,"matches":[],"number":13,"round":3,"score":null,"slot":2,"third_place":false,"winner":null},{"a":{"from":9,"takes":"winner","team":null},"b":{"from":10,"takes":"winner","team":null},"legs":1,"matches":[],"number":14,"round":3,"score":null,"slot":3,"third_place":false,"winner":null},{"a":{"from":11,"takes":"winner","team":null},"b":{"from":12,"takes":"winner","team":null},"legs":1,"matches":[],"number":15,"round":4,"score":null,"slot":0,"third_place":false,"winner":null},{"a":{"from":13,"takes":"winner","team":null},"b":{"from":14,"takes":"winner","team":null},"legs":1,"matches":[],"number":16,"round":4,"score":null,"slot":1,"third_place":false,"winner":null},{"a":{"from":15,"takes":"winner","team":null},"b":{"from":16,"takes":"winner","team":null},"legs":1,"matches":[],"number":17,"round":5,"score":null,"slot":0,"third_place":false,"winner":null}]}''';

KoTree _tree(String json) => KoTree.fromJson(jsonDecode(json) as Map<String, dynamic>);

/// A full bracket of [teams] (a power of two), one leg, optional third place.
Map<String, dynamic> _full(int teams, {bool third = false, Map<int, String> winners = const {}}) {
  final ties = <Map<String, dynamic>>[];
  var number = 1;
  var prev = <int>[];
  var round = 1;
  for (var n = teams ~/ 2; n >= 1; n ~/= 2, round++) {
    final cur = <int>[];
    for (var i = 0; i < n; i++) {
      final a = prev.isEmpty ? {'team': 't${2 * i}'} : {'from': prev[2 * i]};
      final b = prev.isEmpty ? {'team': 't${2 * i + 1}'} : {'from': prev[2 * i + 1]};
      ties.add({'number': number, 'round': round, 'slot': i, 'legs': 1, 'third_place': false,
        'a': a, 'b': b, 'winner': winners[number], 'matches': []});
      cur.add(number++);
    }
    prev = cur;
  }
  if (third) {
    final semis = ties.where((t) => t['round'] == round - 2).map((t) => t['number']).toList();
    ties.add({'number': number, 'round': 0, 'slot': 0, 'legs': 1, 'third_place': true,
      'a': {'from': semis[0], 'takes': 'loser'}, 'b': {'from': semis[1], 'takes': 'loser'},
      'matches': []});
  }
  return {'stage_id': '1', 'rounds': [], 'ties': ties};
}

String _rn(int r) => 'R$r';

void _noOverlap(dynamic layout) {
  final boxes = (layout.boxes as Map).values.toList();
  for (final b in boxes) {
    expect(b.x, greaterThanOrEqualTo(-0.01), reason: 'box ${b.tie.number} off the left');
    expect(b.x + b.w, lessThanOrEqualTo(layout.width + 0.01),
        reason: 'box ${b.tie.number} off the right');
  }
  for (var i = 0; i < boxes.length; i++) {
    for (var j = i + 1; j < boxes.length; j++) {
      final a = boxes[i], b = boxes[j];
      final apart = a.x + a.w <= b.x + 0.01 || b.x + b.w <= a.x + 0.01 ||
          a.y + a.h <= b.y + 0.01 || b.y + b.h <= a.y + 0.01;
      expect(apart, isTrue, reason: 'boxes ${a.tie.number} and ${b.tie.number} overlap');
    }
  }
}

void main() {
  test('parses the feed tree', () {
    final t = _tree(_comp110);
    expect(t.ties, hasLength(17));
    expect(t.roundNames[5]?['ar'], 'R5');
    final m3 = t.ties.firstWhere((x) => x.number == 7);
    expect([m3.a.from, m3.b.from].contains(1), isTrue);
  });

  for (final w in [328.0, 360.0, 780.0]) {
    test('competition 110 fits a ${w.toInt()}px screen without overlap', () {
      final l = buildKnockoutLayout(_tree(_comp110), w, _rn)!;
      expect(l.width, w);
      _noOverlap(l);
      // The final is in the middle row, between the two halves.
      final fin = l.boxes[17]!;
      final above = l.boxes.values.where((b) => b.y < fin.y).length;
      final below = l.boxes.values.where((b) => b.y > fin.y).length;
      expect(above + below, 16);
      expect(above, greaterThan(0));
      expect(below, greaterThan(0));
    });
  }

  test('R32 boxes sit by the R16 match they feed', () {
    final t = _tree(_comp110);
    final l = buildKnockoutLayout(t, 360, _rn)!;
    for (final r16 in t.ties.where((x) => x.round == 2)) {
      for (final s in [r16.a, r16.b]) {
        if (s.from == null) continue;
        final child = l.boxes[s.from]!, parent = l.boxes[r16.number]!;
        expect((child.x + child.w / 2 - (parent.x + parent.w / 2)).abs(),
            lessThanOrEqualTo(parent.w), reason: 'm${s.from} under m${r16.number}');
      }
    }
  });

  test('a full 32-team tree with third place: no overlap, scrolls on a phone', () {
    final l = buildKnockoutLayout(KoTree.fromJson(_full(32, third: true)), 360, _rn)!;
    expect(l.width, greaterThan(360));
    _noOverlap(l);
  });

  test('a half-drawn tree (two finals) has no layout', () {
    final j = _full(4);
    (j['ties'] as List).removeLast();
    expect(buildKnockoutLayout(KoTree.fromJson(j), 360, _rn), isNull);
  });

  test('road: a semi-final loser goes on to the third-place match', () {
    // 8 teams: QF 1-4, SF 5-6, F 7, third 8. t0 wins m1, loses m5 to t2.
    final tree = KoTree.fromJson(_full(8, third: true, winners: {1: 't0', 2: 't2', 5: 't2'}));
    final road = knockoutRoad(tree, 't0');
    expect(road.map((s) => s.tie.number).toList(), [1, 5, 8]);
    expect(road.last.viaLose, isTrue);
  });

  test('road: an open match also shows where a loss would lead', () {
    final tree = KoTree.fromJson(_full(8, third: true, winners: {1: 't0'}));
    final road = knockoutRoad(tree, 't0');
    // m1 won, m5 open → m7 if it wins, m8 if it loses.
    expect(road.map((s) => s.tie.number).toList(), [1, 5, 7, 8]);
  });
}
