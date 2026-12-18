import 'package:flutter_test/flutter_test.dart';
import 'package:youthscores/core/models/competition_data_model.dart';
import 'package:youthscores/core/utils/stats_calculator.dart';

Match _match(String id, Map<String, dynamic> pens, {String status = 'completed'}) =>
    Match.fromJson({
      'match_id': id,
      'home_team_id': '1',
      'away_team_id': '2',
      'status': status,
      'home_score': 1,
      'away_score': 0,
      ...pens,
    });

void main() {
  final teams = [
    Team.fromJson({'team_id': '1', 'name': 'H'}),
    Team.fromJson({'team_id': '2', 'name': 'A'}),
  ];

  test('takers: most scored, then fewest missed, then name', () {
    final matches = [
      _match('1', {
        'home_pen_scored': ['Sure', 'Shaky'],
        'home_pen_missed': ['Shaky'],
        'away_pen_scored': ['Alpha'],
        'home_pen_saves': ['Keeper'],
      }),
      _match('2', {
        'home_pen_scored': ['Sure'],
        'away_pen_missed': ['Miss'],
      }),
      // Not played yet: ignored.
      _match('3', {'home_pen_scored': ['Sure']}, status: 'upcoming'),
    ];
    final takers = StatsCalculator.penaltyTakers(matches, teams);
    expect(takers.map((s) => '${s.name} ${s.scored}/${s.missed}'),
        ['Sure 2/0', 'Alpha 1/0', 'Shaky 1/1', 'Miss 0/1']);

    final saves = StatsCalculator.penaltySaves(matches, teams);
    expect(saves.map((s) => '${s.name} ${s.teamId} ${s.count}'), ['Keeper 1 1']);

    final totals = StatsCalculator.penaltyTotals(matches);
    expect((totals.scored, totals.missed), (4, 2));
  });

  test('an older feed without the fields gives no penalties', () {
    final m = _match('1', {});
    expect(StatsCalculator.penaltyTakers([m], teams), isEmpty);
    expect(StatsCalculator.penaltyTotals([m]).scored, 0);
  });
}
