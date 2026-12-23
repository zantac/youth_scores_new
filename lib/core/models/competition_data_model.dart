import 'standing.dart';

// ── Localized-map helpers (shared by the models below) ───────────────────────
Map<String, String> localizedMap(dynamic raw) {
  if (raw is Map) {
    return Map<String, String>.from(
      raw.map((k, v) => MapEntry(k.toString(), v?.toString() ?? '')),
    );
  }
  if (raw is String && raw.isNotEmpty) return {'ar': raw, 'en': raw};
  return {};
}

Map<String, String>? localizedMapOrNull(dynamic raw) {
  final m = localizedMap(raw);
  return m.isEmpty ? null : m;
}

String pickLocale(Map<String, String>? m, String locale, [String fallback = '']) {
  if (m == null) return fallback;
  // Prefer the selected locale, then the other language (so an Arabic-only name
  // still shows under English, matching the website), then any other non-empty
  // value. A key that is PRESENT but set to an empty string must NOT win — `??`
  // only skips null keys, so a blank `en` was making Arabic-only staff/players
  // vanish when English was selected.
  final sel = m[locale];
  if (sel != null && sel.isNotEmpty) return sel;
  final other = m[locale == 'ar' ? 'en' : 'ar'];
  if (other != null && other.isNotEmpty) return other;
  for (final v in m.values) {
    if (v.isNotEmpty) return v;
  }
  return fallback;
}

class CompetitionData {
  // The competition's own id + title from the feed ('' / null from an older
  // feed), e.g. to follow it from its page.
  final String competitionId;
  final Map<String, String>? title;
  final List<Match> matches;
  final List<Team> teams;
  final List<String> venues;
  // Canonical group order = the order the server returns the standings blocks in
  // (the admin-set order, reorderable with the up/down arrows). Group filters and
  // headers follow it instead of a raw alphabetical sort.
  final List<String> groupOrder;
  // The tables as the server worked them out, in its order. Only it knows which
  // stages each one counts. Empty from an older feed.
  final List<StandingsBlock> standings;
  // Stage names and order, for the stage tabs (see stage_tabs.dart).
  final List<StageInfo> stages;
  // Knockout trees, one per knockout stage that has one (the
  // «الأدوار الإقصائية» tab). Empty from an older feed.
  final List<KoTree> knockout;

  const CompetitionData({
    this.competitionId = '',
    this.title,
    required this.matches,
    required this.teams,
    required this.venues,
    this.groupOrder = const [],
    this.standings = const [],
    this.stages = const [],
    this.knockout = const [],
  });

  factory CompetitionData.fromJson(Map<String, dynamic> json) => CompetitionData(
    competitionId: (json['competition'] is Map
            ? (json['competition'] as Map)['id']?.toString()
            : null) ??
        '',
    title: json['competition'] is Map
        ? localizedMapOrNull((json['competition'] as Map)['title'])
        : null,
    matches: (json['matches'] as List? ?? [])
        .whereType<Map<String, dynamic>>()
        .map(Match.fromJson)
        .toList(),
    teams: (json['teams'] as List? ?? [])
        .whereType<Map<String, dynamic>>()
        .map(Team.fromJson)
        .toList(),
    venues: (json['venues'] as List? ?? [])
        .whereType<String>()
        .toList(),
    // Deduped, first wins: a later stage may reuse an earlier group's name.
    groupOrder: (json['standings'] as List? ?? [])
        .whereType<Map<String, dynamic>>()
        .map(StandingsBlock.tableName)
        .where((g) => g.isNotEmpty)
        .toSet()
        .toList(),
    standings: (json['standings'] as List? ?? [])
        .whereType<Map<String, dynamic>>()
        .map(StandingsBlock.fromJson)
        .toList(),
    stages: (json['stages'] as List? ?? [])
        .whereType<Map<String, dynamic>>()
        .map(StageInfo.fromJson)
        .where((s) => s.id.isNotEmpty)
        .toList(),
    knockout: (json['knockout'] as List? ?? [])
        .whereType<Map<String, dynamic>>()
        .map(KoTree.fromJson)
        .where((t) => t.ties.isNotEmpty)
        .toList(),
  );
}

// ── Knockout tree (server: services/knockout.stage_tree) ─────────────────────
// The server works out scores over both legs and who went through; the app
// only draws. Team ids stay strings like everywhere else in the feed.

/// One side of a tie: a team, or the winner/loser of tie number [from].
/// [team] is filled once known (the drawn team, or whoever came through).
class KoSide {
  final String? team;
  final int? from;
  final bool loser; // takes the loser of [from] (the third-place match)
  const KoSide({this.team, this.from, this.loser = false});

  factory KoSide.fromJson(dynamic raw) {
    final j = raw is Map ? raw : const {};
    final from = j['from'];
    return KoSide(
      team: j['team']?.toString(),
      from: from == null ? null : int.tryParse(from.toString()),
      loser: j['takes'] == 'loser',
    );
  }
}

class KoScore {
  final int a, b;
  final int? aPens, bPens;
  const KoScore(this.a, this.b, this.aPens, this.bPens);
}

class KoTie {
  final int number;
  final int round; // 0 = the third-place match
  final int slot;
  final int legs;
  final bool thirdPlace;
  final KoSide a, b;
  final KoScore? score;
  final String? winner;
  final List<({String id, int leg})> matches;

  const KoTie({
    required this.number,
    required this.round,
    required this.slot,
    required this.legs,
    required this.thirdPlace,
    required this.a,
    required this.b,
    this.score,
    this.winner,
    this.matches = const [],
  });

  KoSide side(bool isA) => isA ? a : b;

  static int _i(dynamic v, [int d = 0]) =>
      v is int ? v : int.tryParse(v?.toString() ?? '') ?? d;
  static int? _iN(dynamic v) => v == null ? null : int.tryParse(v.toString());

  factory KoTie.fromJson(Map<String, dynamic> j) {
    final sc = j['score'] is Map ? j['score'] as Map : null;
    return KoTie(
      number: _i(j['number']),
      round: _i(j['round']),
      slot: _i(j['slot']),
      legs: _i(j['legs'], 1),
      thirdPlace: j['third_place'] == true,
      a: KoSide.fromJson(j['a']),
      b: KoSide.fromJson(j['b']),
      score: sc == null
          ? null
          : KoScore(_i(sc['a']), _i(sc['b']), _iN(sc['a_pens']), _iN(sc['b_pens'])),
      winner: j['winner']?.toString(),
      matches: [
        for (final m in (j['matches'] as List? ?? []).whereType<Map>())
          (id: m['id']?.toString() ?? '', leg: _i(m['leg'], 1)),
      ],
    );
  }
}

class KoTree {
  final String stageId;
  /// Round number → its name ({ar, en}); round 0 is the third-place match.
  final Map<int, Map<String, String>> roundNames;
  final List<KoTie> ties;
  const KoTree({required this.stageId, required this.roundNames, required this.ties});

  factory KoTree.fromJson(Map<String, dynamic> j) => KoTree(
        stageId: j['stage_id']?.toString() ?? '',
        roundNames: {
          for (final r in (j['rounds'] as List? ?? []).whereType<Map>())
            KoTie._i(r['round']): localizedMap(r['name']),
        },
        ties: (j['ties'] as List? ?? [])
            .whereType<Map<String, dynamic>>()
            .map(KoTie.fromJson)
            .toList(),
      );

  bool hasTeam(String id) =>
      ties.any((t) => (t.a.from == null && t.a.team == id) || (t.b.from == null && t.b.team == id));
}

class StageInfo {
  final String id;
  final Map<String, String>? name;
  final int order;

  const StageInfo({required this.id, this.name, this.order = 0});

  factory StageInfo.fromJson(Map<String, dynamic> j) => StageInfo(
    id: j['id']?.toString() ?? '',
    name: localizedMapOrNull(j['name']),
    order: (j['order'] as num?)?.toInt() ?? 0,
  );
}

/// One table of the standings: a group's ([name] '' = no group), tagged with
/// its stage. Two stages may each have a group of the same name («المجموعة
/// الأولى»), so a table is identified by [key], never by its name alone.
class StandingsBlock {
  final String name;
  final String? stageId;
  final Map<String, String>? stageName;
  final int stageOrder;
  final List<Standing> rows;

  const StandingsBlock({
    required this.name,
    required this.rows,
    this.stageId,
    this.stageName,
    this.stageOrder = 0,
  });

  String get key => '${stageId ?? ''}|$name';

  static String tableName(Map<String, dynamic> block) {
    final g = localizedMapOrNull(block['group']);
    return g?['ar'] ?? g?['en'] ?? '';
  }

  factory StandingsBlock.fromJson(Map<String, dynamic> b) {
    final st = b['stage'] is Map ? b['stage'] as Map : null;
    return StandingsBlock(
      name: tableName(b),
      stageId: st?['id']?.toString(),
      stageName: localizedMapOrNull(st?['name']),
      stageOrder: (st?['order'] as num?)?.toInt() ?? 0,
      rows: [
        for (final r in (b['rows'] as List? ?? [])
            .whereType<Map<String, dynamic>>())
          Standing.fromJson(r),
      ],
    );
  }
}

class Match {
  final String id;
  final String group;
  final String week;
  final String date;
  final String time;
  final String homeTeamId;
  final String awayTeamId;
  final String venue;
  /// Set when the venue is linked to the directory — opens its venue page.
  final String? venueId;
  final String status;
  final String? note;
  final int? homeScore;
  final int? awayScore;
  final List<String> homeScorers;
  final List<String> awayScorers;
  final int? homePenalty;
  final int? awayPenalty;
  final List<String> homeYc;
  final List<String> awayYc;
  final List<String> homeRc;
  final List<String> awayRc;
  /// Penalties in play, one name per kick (shootouts excluded): scored and
  /// missed by this side's takers, saved by this side's keeper.
  final List<String> homePenScored;
  final List<String> awayPenScored;
  final List<String> homePenMissed;
  final List<String> awayPenMissed;
  final List<String> homePenSaves;
  final List<String> awayPenSaves;
  final List<String> homeSub;
  final List<String> awaySub;
  final List<String> homeSquad;
  final List<String> awaySquad;
  /// Players who took part (lineup, or a goal/assist/card), for the scorers'
  /// tie-break. Empty from a feed that predates it.
  final List<String> homePlayed;
  final List<String> awayPlayed;
  final String stage;
  /// The stage the match is filed under ('' from an older feed).
  final String stageId;

  const Match({
    required this.id,
    required this.group,
    required this.week,
    required this.date,
    required this.time,
    required this.homeTeamId,
    required this.awayTeamId,
    required this.venue,
    this.venueId,
    required this.status,
    this.note,
    this.homeScore,
    this.awayScore,
    required this.homeScorers,
    required this.awayScorers,
    this.homePenalty,
    this.awayPenalty,
    required this.homeYc,
    required this.awayYc,
    required this.homeRc,
    required this.awayRc,
    this.homePenScored = const [],
    this.awayPenScored = const [],
    this.homePenMissed = const [],
    this.awayPenMissed = const [],
    this.homePenSaves = const [],
    this.awayPenSaves = const [],
    required this.homeSub,
    required this.awaySub,
    required this.homeSquad,
    required this.awaySquad,
    this.homePlayed = const [],
    this.awayPlayed = const [],
    required this.stage,
    this.stageId = '',
  });

  bool get isCompleted => status.toLowerCase() == 'completed';
  bool get isLive      => status.toLowerCase() == 'live';
  bool get isKnockout  => stage.toLowerCase() == 'knockout';

  static List<String> _parseList(dynamic raw) {
    if (raw == null) return const [];
    if (raw is List) {
      return raw
          .map((e) => e?.toString() ?? '')
          .where((s) => s.isNotEmpty)
          .toList();
    }
    if (raw is String && raw.isNotEmpty) return [raw];
    return const [];
  }

  factory Match.fromJson(Map<String, dynamic> json) => Match(
    id:          json['match_id']?.toString() ?? '',
    group:       json['group']?.toString() ?? '',
    week:        json['week']?.toString() ?? '',
    date:        json['date']?.toString() ?? '',
    time:        json['time']?.toString() ?? '',
    homeTeamId:  json['home_team_id']?.toString() ?? '',
    awayTeamId:  json['away_team_id']?.toString() ?? '',
    venue:       json['venue']?.toString() ?? '',
    venueId:     (json['venue_id']?.toString().isNotEmpty ?? false) ? json['venue_id'].toString() : null,
    status:      json['status']?.toString() ?? '',
    note:        json['note']?.toString(),
    homeScore:   _parseInt(json['home_score']),
    awayScore:   _parseInt(json['away_score']),
    homeScorers: _parseList(json['home_scorers']),
    awayScorers: _parseList(json['away_scorers']),
    homePenalty: _parseInt(json['home_penalty']),
    awayPenalty: _parseInt(json['away_penalty']),
    homeYc:      _parseList(json['home_yc']),
    awayYc:      _parseList(json['away_yc']),
    homeRc:      _parseList(json['home_rc']),
    awayRc:      _parseList(json['away_rc']),
    homePenScored: _parseList(json['home_pen_scored']),
    awayPenScored: _parseList(json['away_pen_scored']),
    homePenMissed: _parseList(json['home_pen_missed']),
    awayPenMissed: _parseList(json['away_pen_missed']),
    homePenSaves:  _parseList(json['home_pen_saves']),
    awayPenSaves:  _parseList(json['away_pen_saves']),
    homeSub:     _parseList(json['home_sub']),
    awaySub:     _parseList(json['away_sub']),
    homeSquad:   _parseList(json['home_squade']),
    awaySquad:   _parseList(json['away_squade']),
    homePlayed:  _parseList(json['home_played']),
    awayPlayed:  _parseList(json['away_played']),
    stage:       json['stage']?.toString() ?? '',
    stageId:     json['stage_id']?.toString() ?? '',
  );

  static int? _parseInt(dynamic v) {
    if (v is int) return v;
    if (v == null) return null;
    return int.tryParse(v.toString());
  }
}

/// A team's technical-staff member, carrying the coach id so the UI can link to
/// the coach profile. From the competition feed's `staff` array.
class TeamStaff {
  final int id;
  final Map<String, String> name;
  final Map<String, String>? role;
  final bool current;
  const TeamStaff({required this.id, required this.name, this.role, this.current = true});

  String getName(String locale) => pickLocale(name, locale);
  String? getRole(String locale) {
    final r = pickLocale(role, locale);
    return r.isEmpty ? null : r;
  }

  factory TeamStaff.fromJson(Map<String, dynamic> j) => TeamStaff(
        id: int.tryParse(j['id']?.toString() ?? '') ?? 0,
        name: localizedMap(j['name']),
        role: localizedMapOrNull(j['role']),
        current: j['current'] == true,
      );
}

/// A registered squad player, carrying the player id for linking. From the
/// competition feed's `roster` array.
class RosterPlayer {
  final int id;
  final Map<String, String> name;
  final String? photo;
  final int? shirt;
  final Map<String, String>? position;
  final int? birthYear;
  final bool current;
  const RosterPlayer({
    required this.id,
    required this.name,
    this.photo,
    this.shirt,
    this.position,
    this.birthYear,
    this.current = true,
  });

  String getName(String locale) => pickLocale(name, locale);
  String? getPosition(String locale) {
    final p = pickLocale(position, locale);
    return p.isEmpty ? null : p;
  }

  factory RosterPlayer.fromJson(Map<String, dynamic> j) => RosterPlayer(
        id: int.tryParse(j['id']?.toString() ?? '') ?? 0,
        name: localizedMap(j['name']),
        photo: j['photo']?.toString(),
        shirt: j['shirt'] is int ? j['shirt'] as int : int.tryParse(j['shirt']?.toString() ?? ''),
        position: localizedMapOrNull(j['position']),
        birthYear: j['birth_year'] is int
            ? j['birth_year'] as int
            : int.tryParse(j['birth_year']?.toString() ?? ''),
        current: j['current'] == true,
      );
}

class Team {
  final String id;
  final int? clubId;
  final Map<String, String>? group;
  final Map<String, String> name;
  // The club's own name; `name` may be a team override (academy/sponsor). Where
  // they differ, the club is the identity and `name` sits beneath it.
  final Map<String, String>? clubName;
  // The club's short name for tight spots (the knockout tree): the one the
  // admin typed, else the server's trim of the club name. Null from an older feed.
  final Map<String, String>? shortName;
  final String? logo;
  final String? field;
  final String? fieldUrl;
  final Map<String, String>? city;
  final String? information;
  final Players? players;
  final List<TeamStaff> staff;
  final List<RosterPlayer> roster;
  final int pointDeduction;
  /// Stage id → the team's group in that stage (Arabic-first name, like
  /// [groupKey]). Group names repeat across stages; empty in no group.
  final Map<String, String> stageGroups;

  const Team({
    required this.id,
    this.clubId,
    this.group,
    required this.name,
    this.clubName,
    this.shortName,
    this.logo,
    this.field,
    this.fieldUrl,
    this.city,
    this.information,
    this.players,
    this.staff = const [],
    this.roster = const [],
    this.pointDeduction = 0,
    this.stageGroups = const {},
  });

  String getName(String locale) =>
      name[locale] ?? name['ar'] ?? name['en'] ?? '';

  String? getClubName(String locale) {
    final c = pickLocale(clubName, locale);
    return c.isEmpty ? null : c;
  }

  /// The two-line identity: club name leads, the team's override sits beneath
  /// (alias null when there is no distinct override). Mirrors web `teamNameLines`.
  ({String primary, String? alias}) nameLines(String locale) {
    final n = getName(locale);
    final club = getClubName(locale);
    if (club == null || club == n) return (primary: n, alias: null);
    return (primary: club, alias: n);
  }

  /// Club + override on one line — "Club (Alias)" — for single-line contexts
  /// (share text/cards). Just the club when there is no distinct override.
  String nameInline(String locale) {
    final l = nameLines(locale);
    return l.alias == null ? l.primary : '${l.primary} (${l.alias})';
  }

  /// The short name for the knockout tree, falling back to the club name.
  String getShortName(String locale) {
    final s = pickLocale(shortName, locale);
    return s.isNotEmpty ? s : nameLines(locale).primary;
  }

  // Stable key used for filtering (matches match.group which is always Arabic).
  String? get groupKey => group?['ar'] ?? group?['en'];

  String? getGroup(String locale) {
    if (group == null) return null;
    final val = group![locale] ?? group!['ar'] ?? group!['en'];
    return (val == null || val.isEmpty) ? null : val;
  }

  String? getCity(String locale) {
    if (city == null) return null;
    final val = city![locale] ?? city!['ar'] ?? city!['en'];
    return (val == null || val.isEmpty) ? null : val;
  }

  static Map<String, String>? _toLocalizedMap(dynamic raw) {
    if (raw == null) return null;
    if (raw is Map) {
      final map = Map<String, String>.from(
        raw.map((k, v) => MapEntry(k.toString(), v?.toString() ?? '')),
      );
      return map.isEmpty ? null : map;
    }
    if (raw is String && raw.isNotEmpty) return {'ar': raw, 'en': raw};
    return null;
  }

  factory Team.fromJson(Map<String, dynamic> json) {
    final nameRaw = json['name'];
    Map<String, String> nameMap = {};
    if (nameRaw is Map) {
      nameMap = Map<String, String>.from(
        nameRaw.map((k, v) => MapEntry(k.toString(), v?.toString() ?? '')),
      );
    } else if (nameRaw is String) {
      nameMap = {'ar': nameRaw, 'en': nameRaw};
    }
    return Team(
      id:             json['team_id']?.toString() ?? '',
      clubId:         json['club_id'] is int
                          ? json['club_id'] as int
                          : int.tryParse(json['club_id']?.toString() ?? ''),
      group:          _toLocalizedMap(json['group']),
      stageGroups: {
        for (final g in (json['stage_groups'] as List? ?? [])
            .whereType<Map<String, dynamic>>())
          g['stage_id']?.toString() ?? '': (() {
            final n = _toLocalizedMap(g['group']);
            return ((n?['ar'] ?? '').isNotEmpty ? n!['ar']! : n?['en'] ?? '').trim();
          })(),
      },
      name:           nameMap,
      clubName:       _toLocalizedMap(json['club_name']),
      shortName:      _toLocalizedMap(json['short_name']),
      logo:           json['logo']?.toString(),
      field:          json['field']?.toString(),
      fieldUrl:       json['fieldurl']?.toString(),
      city:           _toLocalizedMap(json['city']),
      information:    json['information']?.toString(),
      players: json['players'] is Map<String, dynamic>
          ? Players.fromJson(json['players'] as Map<String, dynamic>)
          : null,
      staff: (json['staff'] as List? ?? [])
          .whereType<Map<String, dynamic>>()
          .map(TeamStaff.fromJson)
          .toList(),
      roster: (json['roster'] as List? ?? [])
          .whereType<Map<String, dynamic>>()
          .map(RosterPlayer.fromJson)
          .toList(),
      pointDeduction: int.tryParse(json['point_deduction']?.toString() ?? '0') ?? 0,
    );
  }
}

class Players {
  final List<String> coach;
  final List<String> goalkeepers;
  final List<String> defenders;
  final List<String> midfielders;
  final List<String> attackers;

  const Players({
    this.coach = const [],
    required this.goalkeepers,
    required this.defenders,
    required this.midfielders,
    required this.attackers,
  });

  bool get isEmpty =>
      coach.isEmpty &&
      goalkeepers.isEmpty &&
      defenders.isEmpty &&
      midfielders.isEmpty &&
      attackers.isEmpty;

  static List<String> _parseList(dynamic raw) {
    if (raw == null) return const [];
    if (raw is List) {
      return raw
          .map((e) => e?.toString() ?? '')
          .where((s) => s.isNotEmpty)
          .toList();
    }
    if (raw is String && raw.isNotEmpty) return [raw];
    return const [];
  }

  factory Players.fromJson(Map<String, dynamic> json) => Players(
    coach:       _parseList(json['coach']),
    goalkeepers: _parseList(json['goalkeepers']),
    defenders:   _parseList(json['defenders']),
    midfielders: _parseList(json['midfielders']),
    attackers:   _parseList(json['attackers']),
  );
}
