import 'admin_data.dart' show AdminVenue;

/// Venue cleanup (`GET /api/admin/venue-cleanup`) — the free-text venue typed on
/// matches, grouped into likely-same grounds for the admin to link to the
/// directory. Mirrors the web VenueCleanupData.
class VenueLink {
  final int venueId;
  final int count;
  const VenueLink(this.venueId, this.count);
}

class VenueSpelling {
  final String text;
  final int count;
  final List<VenueLink> linked;
  const VenueSpelling({required this.text, required this.count, this.linked = const []});

  bool get isLinked => linked.isNotEmpty;
  int get linkedCount => linked.fold(0, (n, l) => n + l.count);

  VenueSpelling withLink(int? venueId) => VenueSpelling(
        text: text,
        count: count,
        linked: venueId == null ? const [] : [VenueLink(venueId, count)],
      );

  factory VenueSpelling.fromJson(Map<String, dynamic> j) => VenueSpelling(
        text: j['text']?.toString() ?? '',
        count: (j['count'] as num?)?.toInt() ?? 0,
        linked: (j['linked'] as List? ?? [])
            .whereType<Map>()
            .map((e) => VenueLink((e['venue_id'] as num?)?.toInt() ?? 0, (e['count'] as num?)?.toInt() ?? 0))
            .toList(),
      );
}

class VenueGroup {
  final int id;
  final String main;
  final int total;
  final int linked;
  final int? suggestedVenueId;
  final List<VenueSpelling> spellings;
  final List<int> maybe;
  const VenueGroup({
    required this.id,
    required this.main,
    required this.total,
    required this.linked,
    this.suggestedVenueId,
    this.spellings = const [],
    this.maybe = const [],
  });

  bool get done => linked >= total;

  VenueGroup withSpellings(List<VenueSpelling> s) => VenueGroup(
        id: id,
        main: main,
        total: total,
        linked: s.fold(0, (n, x) => n + x.linkedCount),
        suggestedVenueId: suggestedVenueId,
        spellings: s,
        maybe: maybe,
      );

  factory VenueGroup.fromJson(Map<String, dynamic> j) => VenueGroup(
        id: (j['id'] as num?)?.toInt() ?? 0,
        main: j['main']?.toString() ?? '',
        total: (j['total'] as num?)?.toInt() ?? 0,
        linked: (j['linked'] as num?)?.toInt() ?? 0,
        suggestedVenueId: (j['suggested_venue_id'] as num?)?.toInt(),
        spellings: (j['spellings'] as List? ?? [])
            .whereType<Map>()
            .map((e) => VenueSpelling.fromJson(e.cast<String, dynamic>()))
            .toList(),
        maybe: (j['maybe'] as List? ?? []).map((e) => (e as num).toInt()).toList(),
      );
}

class VenueCleanupData {
  final int matches;
  final int linked;
  final int spellingCount;
  final int groupCount;
  final List<AdminVenue> venues;
  final List<VenueGroup> groups;
  const VenueCleanupData({
    this.matches = 0,
    this.linked = 0,
    this.spellingCount = 0,
    this.groupCount = 0,
    this.venues = const [],
    this.groups = const [],
  });

  VenueCleanupData copyWith({int? linked, List<AdminVenue>? venues, List<VenueGroup>? groups}) =>
      VenueCleanupData(
        matches: matches,
        linked: linked ?? this.linked,
        spellingCount: spellingCount,
        groupCount: groupCount,
        venues: venues ?? this.venues,
        groups: groups ?? this.groups,
      );

  factory VenueCleanupData.fromJson(Map<String, dynamic> j) {
    final s = (j['stats'] as Map?)?.cast<String, dynamic>() ?? const {};
    return VenueCleanupData(
      matches: (s['matches'] as num?)?.toInt() ?? 0,
      linked: (s['linked'] as num?)?.toInt() ?? 0,
      spellingCount: (s['spellings'] as num?)?.toInt() ?? 0,
      groupCount: (s['groups'] as num?)?.toInt() ?? 0,
      venues: (j['venues'] as List? ?? [])
          .whereType<Map>()
          .map((e) => AdminVenue.fromJson(e.cast<String, dynamic>()))
          .toList(),
      groups: (j['groups'] as List? ?? [])
          .whereType<Map>()
          .map((e) => VenueGroup.fromJson(e.cast<String, dynamic>()))
          .toList(),
    );
  }
}
