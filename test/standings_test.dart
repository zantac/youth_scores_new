import 'package:flutter_test/flutter_test.dart';
import 'package:youthscores/core/models/competition_data_model.dart';

void main() {
  test("the server's tables are used as sent", () {
    final c = CompetitionData.fromJson({
      'standings': [
        {
          'group': {'ar': '2A', 'en': ''},
          'rows': [
            {'team_id': '7', 'position': 1, 'played': 16, 'won': 10, 'drawn': 3,
              'lost': 3, 'goals_for': 30, 'goals_against': 12, 'points': 30,
              'point_deduction': 3},
            {'team_id': '9', 'position': 2, 'played': 16, 'points': 20},
          ],
        },
        {'group': null, 'rows': <dynamic>[]},
      ],
    });
    expect(c.standings.keys, ['2A', '']);
    final first = c.standings['2A']!.first;
    expect([first.teamId, first.position, first.points, first.goalDiff],
        ['7', 1, 30, 18]); // points already net of the deduction
    expect(c.groupOrder, ['2A']);
  });

  test('an older feed has none, so the app falls back', () {
    expect(CompetitionData.fromJson({}).standings, isEmpty);
  });
}
