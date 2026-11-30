import 'package:flutter_test/flutter_test.dart';
import 'package:youthscores/core/models/admin/match_draft.dart';

const _empty = {
  'home_score': '',
  'away_score': '',
  'home_penalty_score': '',
  'away_penalty_score': '',
  'status': 'scheduled',
  'week': '7',
  'venue': '',
  'note': '',
  'date': '',
  'time': '',
};

void main() {
  test('saving one field sends only that field', () {
    final body = changedMatchFields(_empty, {..._empty, 'venue': 'Cairo'});
    expect(body, {'venue': 'Cairo'});
    expect(changedMatchFields(_empty, {..._empty}), isEmpty);
  });

  test('scores go together, and a result on an undated match sends no date', () {
    final body = changedMatchFields(
        _empty, {..._empty, 'home_score': '2', 'status': 'completed'});
    expect(body, {'home_score': 2, 'away_score': null, 'status': 'completed'});
  });

  test('clearing the date sends it empty, with the time', () {
    final dated = {..._empty, 'date': '2026-11-01', 'time': '15:00'};
    expect(changedMatchFields(dated, _empty), {'date': '', 'time': ''});
  });

  test('asks only when a save leaves a score on a scheduled match', () {
    bool asks(MatchFields was, MatchFields now) =>
        scoresScheduledMatch(now, changedMatchFields(was, now));
    final scored = {..._empty, 'home_score': '0', 'away_score': '0'};
    expect(asks(_empty, scored), isTrue);
    expect(asks(_empty, {...scored, 'status': 'completed'}), isFalse);
    expect(asks(_empty, {..._empty, 'home_score': '1'}), isFalse);
    expect(asks(scored, {...scored, 'venue': 'Cairo'}), isFalse);
    expect(asks({...scored, 'status': 'completed'}, scored), isTrue);
  });

  test("another admin's result survives the next save", () {
    final server = {..._empty, 'home_score': '2', 'away_score': '1', 'venue': 'Cairo'};
    final shown = rebaseMatchFields(
        {..._empty, 'venue': 'Cairo', 'note': 'typed'}, _empty, server);
    expect(shown['home_score'], '2');
    expect(shown['note'], 'typed');
    expect(changedMatchFields(server, shown), {'note': 'typed'});
  });
}
