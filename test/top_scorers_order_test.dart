import 'package:flutter_test/flutter_test.dart';
import 'package:youthscores/core/models/competition_data_model.dart';
import 'package:youthscores/core/utils/stats_calculator.dart';

Match _match(String id, List<String> scorers, {List<String> played = const []}) =>
    Match.fromJson({
      'match_id': id,
      'home_team_id': '1',
      'away_team_id': '2',
      'status': 'completed',
      'home_score': 2,
      'away_score': 0,
      'home_scorers': scorers,
      'home_played': played,
    });

void main() {
  final teams = [
    Team.fromJson({'team_id': '1', 'name': 'H'}),
    Team.fromJson({'team_id': '2', 'name': 'A'}),
  ];

  test('level on goals: fewer matches, then goals + assists, then name', () {
    // All four score 2. Slow also played a third match without scoring;
    // Bravo has an assist; Alpha and Charlie are level on everything.
    final matches = [
      _match('1', ['Slow', 'Charlie', 'Alpha', 'Bravo']),
      _match('2', ['Slow', 'Charlie', 'Alpha', 'Bravo', 'assists', 'Bravo']),
      _match('3', [], played: ['Slow']),
    ];
    final order = StatsCalculator.topScorers(matches, teams).map((s) => s.name);
    expect(order, ['Bravo', 'Alpha', 'Charlie', 'Slow']);
  });

  test('more goals still wins over fewer matches', () {
    final matches = [
      _match('1', ['Few']),
      _match('2', ['Many', 'Many'], played: ['Few']),
      _match('3', ['Many']),
    ];
    final order = StatsCalculator.topScorers(matches, teams).map((s) => s.name);
    expect(order, ['Many', 'Few']);
  });
}
