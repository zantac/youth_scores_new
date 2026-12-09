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
    expect(c.standings.map((t) => t.name), ['2A', '']);
    final first = c.standings.first.rows.first;
    expect([first.teamId, first.position, first.points, first.goalDiff],
        ['7', 1, 30, 18]); // points already net of the deduction
    expect(c.groupOrder, ['2A']);
  });

  test("the feed's competition id and title are kept, for following it", () {
    final c = CompetitionData.fromJson({
      'competition': {'id': 98, 'title': {'ar': 'دوري', 'en': 'League'}},
    });
    expect(c.competitionId, '98');
    expect(c.title, {'ar': 'دوري', 'en': 'League'});
    expect(CompetitionData.fromJson({}).competitionId, '');
  });

  test('an older feed has none, so the app falls back', () {
    expect(CompetitionData.fromJson({}).standings, isEmpty);
  });

  test("same-named groups of two stages don't replace each other", () {
    Map<String, dynamic> block(String stage, String team) => {
          'group': {'ar': 'المجموعة الأولى', 'en': ''},
          'stage': {'id': stage, 'name': {'ar': 'م$stage', 'en': ''}, 'order': 1},
          'rows': [{'team_id': team, 'position': 1}],
        };
    final c = CompetitionData.fromJson({
      'standings': [block('1', '7'), block('2', '9')],
    });
    expect(c.standings.map((t) => t.key), ['1|المجموعة الأولى', '2|المجموعة الأولى']);
    expect(c.standings.map((t) => t.rows.single.teamId), ['7', '9']);
    expect(c.groupOrder, ['المجموعة الأولى']);
  });
}
