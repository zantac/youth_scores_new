import 'package:flutter_test/flutter_test.dart';
import 'package:youthscores/core/models/competition_data_model.dart';
import 'package:youthscores/core/utils/stage_tabs.dart';

Map<String, dynamic> _block(String stage) => {
      'group': {'ar': 'المجموعة الأولى', 'en': ''},
      'stage': {'id': stage, 'name': {'ar': 'م$stage', 'en': ''}, 'order': int.parse(stage)},
      'rows': <dynamic>[],
    };

Map<String, dynamic> _match(String id, String stage) =>
    {'match_id': id, 'stage_id': stage, 'group': 'المجموعة الأولى'};

void main() {
  final stages = [
    {'id': '1', 'name': {'ar': 'الأولى', 'en': ''}, 'order': 1},
    {'id': '2', 'name': {'ar': 'الثانية', 'en': ''}, 'order': 2},
  ];

  test('groups over two stages get a tab each, opening on the latest with fixtures', () {
    final c = CompetitionData.fromJson({
      'standings': [_block('1'), _block('2')],
      'stages': stages,
      'matches': [_match('a', '1'), _match('b', '2')],
      'teams': [
        {'team_id': '7', 'stage_groups': [
          {'stage_id': '1', 'group': {'ar': 'المجموعة الأولى', 'en': ''}},
          {'stage_id': '2', 'group': {'ar': 'المجموعة الأولى', 'en': ''}},
        ]},
      ],
    });
    final tabs = stageTabs(c, c.matches.map((m) => m.stageId));
    expect(tabs.map((s) => s.id), ['1', '2']);
    expect(currentStageId(tabs, c.matches), '2');
    expect(c.teams.single.stageGroups, {'1': 'المجموعة الأولى', '2': 'المجموعة الأولى'});
  });

  test('stage 2 without fixtures yet: open on stage 1', () {
    final c = CompetitionData.fromJson({
      'standings': [_block('1'), _block('2')],
      'stages': stages,
      'matches': [_match('a', '1')],
    });
    final tabs = stageTabs(c, ['1', '2']);
    expect(currentStageId(tabs, c.matches), '1');
  });

  test('a league or one group stage: no tabs', () {
    final league = CompetitionData.fromJson({
      'standings': [{'group': null, 'stage': null, 'rows': <dynamic>[]}],
      'stages': stages,
      'matches': [_match('a', '1'), _match('b', '2')],
    });
    expect(stageTabs(league, ['1', '2']), isEmpty);
    final oneStage = CompetitionData.fromJson({
      'standings': [_block('1'), _block('1')],
      'stages': stages,
    });
    expect(stageTabs(oneStage, ['1', '2']), isEmpty);
  });
}
