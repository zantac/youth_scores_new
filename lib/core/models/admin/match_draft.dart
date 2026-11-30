import 'match_entry.dart';

/// The match editor's fields as text, for comparing what is on screen with what
/// the server last returned. `''` means empty.
typedef MatchFields = Map<String, String>;

const _scores = ['home_score', 'away_score'];
const _penalties = ['home_penalty_score', 'away_penalty_score'];

// Fields listed together are saved together: half of one admin's result or
// kick-off mixed with half of another's would be wrong for both.
const _units = [
  _scores,
  _penalties,
  ['date', 'time'],
  ['status'],
  ['week'],
  ['venue'],
  ['note'],
];

MatchFields matchFields(EntryMatch m) => {
      'home_score': m.row.homeScore?.toString() ?? '',
      'away_score': m.row.awayScore?.toString() ?? '',
      'home_penalty_score': m.homePenaltyScore?.toString() ?? '',
      'away_penalty_score': m.awayPenaltyScore?.toString() ?? '',
      'status': m.row.status,
      'week': m.row.week,
      'venue': m.venue,
      'note': m.note,
      'date': m.row.date,
      'time': m.row.time,
    };

/// The request body holding only what differs from [saved]. Sending everything
/// would let an editor opened earlier put back an old score while only the venue
/// was being changed.
Map<String, dynamic> changedMatchFields(MatchFields saved, MatchFields shown) {
  final body = <String, dynamic>{};
  for (final unit in _units) {
    if (unit.every((k) => saved[k] == shown[k])) continue;
    for (final k in unit) {
      final v = shown[k] ?? '';
      body[k] =
          _scores.contains(k) || _penalties.contains(k) ? int.tryParse(v) : v;
    }
  }
  return body;
}

/// Whether [body] would leave a full score on a match that is still scheduled,
/// where it counts nowhere. Only when this save touches the score or status, so
/// changing the venue of such a match doesn't ask again.
bool scoresScheduledMatch(MatchFields shown, Map<String, dynamic> body) =>
    shown['status'] == 'scheduled' &&
    _scores.every((k) => (shown[k] ?? '').isNotEmpty) &&
    (body.containsKey('home_score') || body.containsKey('status'));

/// What to show once the server returns a newer match: the new value wherever the
/// field wasn't touched, and the typed text elsewhere.
MatchFields rebaseMatchFields(
        MatchFields shown, MatchFields was, MatchFields now) =>
    {
      for (final k in now.keys)
        k: shown[k] == was[k] ? now[k]! : (shown[k] ?? ''),
    };
