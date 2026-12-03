import 'competition_data_model.dart' show localizedMap, localizedMapOrNull, pickLocale;
import 'home_match.dart';

/// A competition hosted at a venue, with its season — the venue page's filters.
class VenueCompetition {
  final int id;
  final Map<String, String> title;
  final int matches;
  final int? seasonId;
  final Map<String, String>? seasonName;
  const VenueCompetition({
    required this.id,
    required this.title,
    required this.matches,
    this.seasonId,
    this.seasonName,
  });

  String getTitle(String locale) => pickLocale(title, locale);

  factory VenueCompetition.fromJson(Map<String, dynamic> j) {
    final s = (j['season'] as Map?)?.cast<String, dynamic>();
    return VenueCompetition(
      id: (j['id'] as num?)?.toInt() ?? 0,
      title: localizedMap(j['title']),
      matches: (j['matches'] as num?)?.toInt() ?? 0,
      seasonId: (s?['id'] as num?)?.toInt(),
      seasonName: s != null ? localizedMapOrNull(s['name']) : null,
    );
  }
}

class VenueStats {
  final int matches;
  final int played;
  final int goals;
  final double? avgGoals;
  final int competitions;
  final int teams;
  const VenueStats({
    this.matches = 0,
    this.played = 0,
    this.goals = 0,
    this.avgGoals,
    this.competitions = 0,
    this.teams = 0,
  });

  factory VenueStats.fromJson(Map<String, dynamic> j) => VenueStats(
        matches: (j['matches'] as num?)?.toInt() ?? 0,
        played: (j['played'] as num?)?.toInt() ?? 0,
        goals: (j['goals'] as num?)?.toInt() ?? 0,
        avgGoals: (j['avg_goals'] as num?)?.toDouble(),
        competitions: (j['competitions'] as num?)?.toInt() ?? 0,
        teams: (j['teams'] as num?)?.toInt() ?? 0,
      );
}

/// A ground's public page (`/api/venues/<id>`): map link, headline numbers, the
/// competitions it hosted and every match linked to it (newest first).
class VenuePublic {
  final int id;
  final Map<String, String> name;
  final String? url;
  /// Booking contact: the manager's name and a wa.me link whose message says
  /// the visitor came from youthscores (built by the backend).
  final String? managerName;
  final String? whatsappUrl;
  final VenueStats stats;
  final List<VenueCompetition> competitions;
  final List<HomeMatch> matches;
  const VenuePublic({
    required this.id,
    required this.name,
    this.url,
    this.managerName,
    this.whatsappUrl,
    this.stats = const VenueStats(),
    this.competitions = const [],
    this.matches = const [],
  });

  String getName(String locale) => pickLocale(name, locale);

  factory VenuePublic.fromJson(Map<String, dynamic> j) => VenuePublic(
        id: (j['id'] as num?)?.toInt() ?? 0,
        name: localizedMap(j['name']),
        url: (j['url']?.toString().isNotEmpty ?? false) ? j['url'].toString() : null,
        managerName: (j['manager_name']?.toString().isNotEmpty ?? false)
            ? j['manager_name'].toString()
            : null,
        whatsappUrl: (j['whatsapp_url']?.toString().isNotEmpty ?? false)
            ? j['whatsapp_url'].toString()
            : null,
        stats: VenueStats.fromJson((j['stats'] as Map?)?.cast<String, dynamic>() ?? const {}),
        competitions: (j['competitions'] as List? ?? [])
            .whereType<Map<String, dynamic>>()
            .map(VenueCompetition.fromJson)
            .toList(),
        matches: (j['matches'] as List? ?? [])
            .whereType<Map<String, dynamic>>()
            .map(HomeMatch.fromJson)
            .toList(),
      );
}
