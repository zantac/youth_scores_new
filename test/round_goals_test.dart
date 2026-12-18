import 'package:flutter_test/flutter_test.dart';
import 'package:youthscores/core/models/competition_data_model.dart';
import 'package:youthscores/core/utils/stats_calculator.dart';

Match _m(String week, String status, [int? h, int? a]) => Match.fromJson({
      'match_id': '$week-$status-$h-$a',
      'week': week,
      'status': status,
      'home_score': h,
      'away_score': a,
    });

void main() {
  test('most and fewest goals over fully played rounds, ties listed', () {
    final r = StatsCalculator.roundGoalExtremes([
      _m('1', 'completed', 3, 2), _m('1', 'completed', 1, 0), // 6
      _m('2', 'completed', 0, 0), _m('2', 'postponed'), // 0, postponed doesn't hold it open
      _m('3', 'completed', 2, 2), _m('3', 'cancelled'), _m('3', 'completed', 1, 1), // 6
      _m('4', 'completed', 0, 0), _m('4', 'upcoming'), // still being played: left out
      _m('', 'completed', 9, 9), // no round: left out
    ]);
    expect(r.top.map((x) => '${x.round}:${x.goals}:${x.matches}'), ['1:6:2', '3:6:2']);
    expect(r.low.map((x) => '${x.round}:${x.goals}'), ['2:0']);
    expect(r.top.first.label(true), 'الجولة 1');
  });

  test('one round only: no separate lowest', () {
    final r = StatsCalculator.roundGoalExtremes([_m('ربع النهائي', 'completed', 2, 1)]);
    expect(r.top.single.label(true), 'ربع النهائي');
    expect(r.low, isEmpty);
  });
}
