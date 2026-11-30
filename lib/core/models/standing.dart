class Standing {
  final String teamId;
  int position     = 0;
  int points       = 0;
  int played       = 0;
  int won          = 0;
  int drawn        = 0;
  int lost         = 0;
  int goalsFor     = 0;
  int goalsAgainst = 0;

  Standing(this.teamId, {int pointDeduction = 0}) {
    points -= pointDeduction;
  }

  /// A row of a table the server worked out; its points already include any
  /// deduction.
  factory Standing.fromJson(Map<String, dynamic> j) {
    int n(String key) => (j[key] as num?)?.toInt() ?? 0;
    return Standing(j['team_id']?.toString() ?? '')
      ..position = n('position')
      ..points = n('points')
      ..played = n('played')
      ..won = n('won')
      ..drawn = n('drawn')
      ..lost = n('lost')
      ..goalsFor = n('goals_for')
      ..goalsAgainst = n('goals_against');
  }

  int get goalDiff => goalsFor - goalsAgainst;
}
