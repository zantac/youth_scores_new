import '../utils/cairo_time.dart';

class ConfigData {
  final List<Season> seasons;
  final List<Venue> venues;
  final List<NewsItem> news;
  final List<AdItem> ads;
  final AdSettings adSettings;
  final AppVersion? appVersion;

  const ConfigData({
    required this.seasons,
    required this.venues,
    required this.news,
    required this.ads,
    this.adSettings = AdSettings.defaults,
    this.appVersion,
  });

  factory ConfigData.fromJson(Map<String, dynamic> json) => ConfigData(
    seasons: (json['seasons'] as List? ?? [])
        .whereType<Map<String, dynamic>>()
        .map(Season.fromJson)
        .toList(),
    venues: (json['venues'] as List? ?? [])
        .whereType<Map<String, dynamic>>()
        .map(Venue.fromJson)
        .toList(),
    news: (json['news'] as List? ?? [])
        .whereType<Map<String, dynamic>>()
        .map(NewsItem.fromJson)
        .toList()
        ..sort((a, b) => b.date.compareTo(a.date)),
    ads: (json['Ads'] as List? ?? [])
        .whereType<Map<String, dynamic>>()
        .map(AdItem.fromJson)
        .toList(),
    adSettings: json['ad_settings'] is Map<String, dynamic>
        ? AdSettings.fromJson(json['ad_settings'] as Map<String, dynamic>)
        : AdSettings.defaults,
    appVersion: json['app_version'] is Map<String, dynamic>
        ? AppVersion.fromJson(json['app_version'] as Map<String, dynamic>)
        : null,
  );
}

class Season {
  final String name;
  final List<Competition> competitions;

  const Season({required this.name, required this.competitions});

  // The season label is a year range (e.g. "2025-2026"), the same in both
  // languages. The backend may send it either as a plain string or as a
  // localized {ar, en} object — flatten both to one string so the card shows
  // the name, not a raw map.
  static String _seasonName(dynamic v) {
    if (v is Map) return (v['ar'] ?? v['en'] ?? '').toString();
    return v?.toString() ?? '';
  }

  factory Season.fromJson(Map<String, dynamic> json) => Season(
    name: _seasonName(json['season']),
    competitions: (json['competitions'] as List? ?? [])
        .whereType<Map<String, dynamic>>()
        .map(Competition.fromJson)
        .toList(),
  );
}

class Competition {
  final String id;
  final Map<String, String> name;
  final List<AgeGroup> ages;

  const Competition({required this.id, required this.name, required this.ages});

  String getName(String locale) =>
      name[locale] ?? name['en'] ?? name['ar'] ?? '';

  factory Competition.fromJson(Map<String, dynamic> json) {
    final nameRaw = json['name'];
    Map<String, String> nameMap = {};
    if (nameRaw is Map) {
      nameMap = Map<String, String>.from(
        nameRaw.map((k, v) => MapEntry(k.toString(), v?.toString() ?? '')),
      );
    } else if (nameRaw is String) {
      nameMap = {'ar': nameRaw, 'en': nameRaw};
    }
    return Competition(
      id: json['competition_id']?.toString() ?? '',
      name: nameMap,
      ages: (json['ages'] as List? ?? [])
          .whereType<Map<String, dynamic>>()
          .map(AgeGroup.fromJson)
          .toList(),
    );
  }
}

class AgeGroup {
  final String age;
  // Bilingual age-group label (config `age_name`). `age` stays a plain string
  // for older data; prefer the localized name and fall back to it.
  final Map<String, String>? ageName;
  final List<int>? matchDays;
  final String? directMatchesUrl;
  final List<Sector> sectors;

  const AgeGroup({
    required this.age,
    this.ageName,
    this.matchDays,
    this.directMatchesUrl,
    this.sectors = const [],
  });

  bool get hasSectors => sectors.isNotEmpty;

  String getName(String locale) {
    final n = ageName;
    if (n != null) {
      final v = n[locale] ?? n['ar'] ?? n['en'];
      if (v != null && v.isNotEmpty) return v;
    }
    return age;
  }

  factory AgeGroup.fromJson(Map<String, dynamic> json) {
    final sectorRaw = json['sector'];
    final urlRaw    = json['matchesurl'];

    final ageNameRaw = json['age_name'];
    Map<String, String>? ageNameMap;
    if (ageNameRaw is Map && ageNameRaw.isNotEmpty) {
      ageNameMap = Map<String, String>.from(
        ageNameRaw.map((k, v) => MapEntry(k.toString(), v?.toString() ?? '')),
      );
    } else if (ageNameRaw is String && ageNameRaw.isNotEmpty) {
      ageNameMap = {'ar': ageNameRaw, 'en': ageNameRaw};
    }

    List<Sector> sectors = [];
    String? directUrl;

    if (sectorRaw is Map && sectorRaw.isNotEmpty) {
      // JSON: sector: { ar: [...], en: [...] }  +  matchesurl: [...]
      final arNames = _toStringList(sectorRaw['ar']);
      final enNames = _toStringList(sectorRaw['en']);
      final urls    = _toStringList(urlRaw);

      for (var i = 0; i < urls.length; i++) {
        if (urls[i].isEmpty) continue;
        sectors.add(Sector(
          name: {
            'ar': i < arNames.length ? arNames[i] : '',
            'en': i < enNames.length ? enNames[i] : '',
          },
          url: urls[i],
        ));
      }
    } else if (sectorRaw is List && sectorRaw.isNotEmpty) {
      // Legacy format: sector is a flat list of strings
      final urls = _toStringList(urlRaw);
      for (var i = 0; i < sectorRaw.length; i++) {
        final name = sectorRaw[i]?.toString() ?? '';
        final url  = i < urls.length ? urls[i] : '';
        if (name.isNotEmpty && url.isNotEmpty) {
          sectors.add(Sector(name: {'ar': name, 'en': name}, url: url));
        }
      }
    } else {
      // No sectors — single direct URL
      if (urlRaw is String) {
        directUrl = urlRaw.isNotEmpty ? urlRaw : null;
      } else if (urlRaw is List && urlRaw.isNotEmpty) {
        directUrl = urlRaw.first?.toString();
      }
    }

    final matchDaysRaw = json['match_days'];
    final matchDays = matchDaysRaw is List
        ? matchDaysRaw.map((e) => int.tryParse(e.toString()) ?? -1).where((d) => d >= 0).toList()
        : null;

    return AgeGroup(
      age: json['age']?.toString() ?? '',
      ageName: ageNameMap,
      matchDays: matchDays,
      directMatchesUrl: directUrl,
      sectors: sectors,
    );
  }

  static List<String> _toStringList(dynamic raw) {
    if (raw is List) {
      return raw.map((e) => e?.toString() ?? '').toList();
    }
    return const [];
  }
}

class Sector {
  final Map<String, String> name;
  final String url;

  const Sector({required this.name, required this.url});

  String getName(String locale) =>
      name[locale] ?? name['ar'] ?? name['en'] ?? '';}


String? _nonEmpty(Object? v) {
  final s = v?.toString().trim() ?? '';
  return s.isEmpty ? null : s;
}

class Venue {
  final String id;
  final Map<String, String> name;
  final String? url;
  /// Matches linked to this venue (absent on older backends).
  final int? matches;
  /// Who rents the ground out, and a wa.me link with the youthscores referral
  /// message already in it (built by the backend). Null when not set.
  final String? managerName;
  final String? whatsappUrl;

  const Venue({
    required this.id,
    required this.name,
    this.url,
    this.matches,
    this.managerName,
    this.whatsappUrl,
  });

  String getName(String locale) =>
      name[locale] ?? name['ar'] ?? name['en'] ?? '';

  factory Venue.fromJson(Map<String, dynamic> json) {
    final nameRaw = json['name'];
    Map<String, String> nameMap = {};
    if (nameRaw is Map) {
      nameMap = Map<String, String>.from(
        nameRaw.map((k, v) => MapEntry(k.toString(), v?.toString() ?? '')),
      );
    } else if (nameRaw is String) {
      nameMap = {'ar': nameRaw, 'en': nameRaw};
    }
    return Venue(
      id: json['venue_id']?.toString() ?? '',
      name: nameMap,
      url: json['url']?.toString(),
      matches: (json['matches'] as num?)?.toInt(),
      managerName: _nonEmpty(json['manager_name']),
      whatsappUrl: _nonEmpty(json['whatsapp_url']),
    );
  }
}

class NewsItem {
  final int? id;
  final String date;
  final Map<String, String> title;
  final String? image;
  final Map<String, String>? details;
  final List<String> images;

  const NewsItem({
    this.id,
    required this.date,
    required this.title,
    this.image,
    this.details,
    this.images = const [],
  });

  String getTitle(String locale) =>
      title[locale] ?? title['ar'] ?? title['en'] ?? '';

  /// Stable per-article key for seen/read tracking, matching the website's
  /// scheme: a DB id when present, else date+title so an id-less row still
  /// tracks. See [SeenService].
  String get seenKey =>
      id != null ? 'n$id' : 'd$date|${title['ar'] ?? ''}';

  String? getDetails(String locale) {
    if (details == null) return null;
    final val = details![locale] ?? details!['ar'] ?? details!['en'];
    return (val == null || val.isEmpty) ? null : val;
  }

  List<String> get allImages {
    if (images.isNotEmpty) return images;
    if (image != null && image!.startsWith('http')) return [image!];
    return [];
  }

  factory NewsItem.fromJson(Map<String, dynamic> json) {
    final titleRaw = json['title'];
    Map<String, String> titleMap = {};
    if (titleRaw is Map) {
      titleMap = Map<String, String>.from(
        titleRaw.map((k, v) => MapEntry(k.toString(), v?.toString() ?? '')),
      );
    } else if (titleRaw is String) {
      titleMap = {'ar': titleRaw, 'en': titleRaw};
    }

    final detailsRaw = json['details'];
    Map<String, String>? detailsMap;
    if (detailsRaw is Map) {
      detailsMap = Map<String, String>.from(
        detailsRaw.map((k, v) => MapEntry(k.toString(), v?.toString() ?? '')),
      );
    } else if (detailsRaw is String && detailsRaw.isNotEmpty) {
      detailsMap = {'ar': detailsRaw, 'en': detailsRaw};
    }

    return NewsItem(
      id:      (json['id'] as num?)?.toInt(),
      date:    json['date']?.toString() ?? '',
      title:   titleMap,
      image:   json['image']?.toString(),
      details: detailsMap,
      images: (json['images'] as List? ?? [])
          .map((e) => e?.toString() ?? '')
          .where((s) => s.startsWith('http'))
          .toList(),
    );
  }
}

class AdItem {
  final int id;
  final String name;
  final String? image;
  final String? youtubeVideo;
  final String? facebookLink;
  final String? mobileNumber;
  final String? whatsappNumber;
  final String? location;
  final String? locationUrl;
  final String? link;        // primary tap-through URL (whole-ad tap)
  final int weight;          // rotation weight (higher = shown more often)
  final String placement;    // interstitial | feed | both
  final int feedPosition;    // feed card shows after the Nth match (from anchor)
  final int? feedRepeat;     // repeat every N matches after that; null = once
  final String format;       // feed creative shape: banner (2:1 card) | square (1:1 rail tile)
  final String? startDate;
  final String? expireDate;

  const AdItem({
    this.id = 0,
    required this.name,
    this.image,
    this.youtubeVideo,
    this.facebookLink,
    this.mobileNumber,
    this.whatsappNumber,
    this.location,
    this.locationUrl,
    this.link,
    this.weight = 1,
    this.placement = 'interstitial',
    this.feedPosition = 3,
    this.feedRepeat,
    this.format = 'banner',
    this.startDate,
    this.expireDate,
  });

  /// Whether this ad runs on the given surface ('interstitial' or 'feed').
  bool showsOn(String surface) => placement == surface || placement == 'both';

  /// Whether the ad runs today (Cairo): started and not yet ended. The server
  /// only sends running ads; this guards a cached config that still carries one
  /// that has since ended, or one the admin scheduled for later.
  bool get isLive {
    final today = cairoToday();
    DateTime? day(String? raw) {
      final d = raw == null || raw.isEmpty ? null : DateTime.tryParse(raw);
      return d == null ? null : DateTime(d.year, d.month, d.day);
    }

    final start = day(startDate);
    if (start != null && start.isAfter(today)) return false;
    final end = day(expireDate);
    return end == null || !end.isBefore(today);
  }

  factory AdItem.fromJson(Map<String, dynamic> json) => AdItem(
    id: int.tryParse(json['id']?.toString() ?? '') ?? 0,
    name: json['name']?.toString() ?? '',
    image: json['image']?.toString(),
    youtubeVideo: json['youtube_video']?.toString(),
    facebookLink: json['facebook_link']?.toString(),
    mobileNumber: json['mobile_number']?.toString(),
    whatsappNumber: json['whatsapp_number']?.toString(),
    location: json['location']?.toString(),
    locationUrl: json['location_url']?.toString(),
    link: json['link']?.toString(),
    weight: int.tryParse(json['weight']?.toString() ?? '') ?? 1,
    placement: json['placement']?.toString() ?? 'interstitial',
    feedPosition: int.tryParse(json['feed_position']?.toString() ?? '') ?? 3,
    feedRepeat: int.tryParse(json['feed_repeat']?.toString() ?? ''),
    format: json['format']?.toString() ?? 'banner',
    startDate: json['start_date']?.toString(),
    expireDate: json['expire_date']?.toString(),
  );
}

/// How often the fullscreen ad may show — one rule for the app and the website,
/// set in the admin and served with the config.
class AdSettings {
  /// Minutes after one interstitial before the next; 0 = every competition open.
  final int gapMinutes;

  /// Seconds before the interstitial can be closed.
  final int countdownSeconds;

  const AdSettings({required this.gapMinutes, required this.countdownSeconds});

  /// Used until the config (or an older cached copy without the field) says
  /// otherwise. Same numbers as the server defaults.
  static const defaults = AdSettings(gapMinutes: 3, countdownSeconds: 5);

  factory AdSettings.fromJson(Map<String, dynamic> json) {
    int n(Object? v, int d) {
      final x = v is int ? v : int.tryParse('${v ?? ''}');
      return x != null && x >= 0 ? x : d;
    }

    return AdSettings(
      gapMinutes: n(json['interstitial_gap_minutes'], defaults.gapMinutes),
      countdownSeconds:
          n(json['countdown_seconds'], defaults.countdownSeconds),
    );
  }
}

class AppVersion {
  final String versionCode;
  final String versionName;
  final bool forceUpdate;

  const AppVersion({
    required this.versionCode,
    required this.versionName,
    this.forceUpdate = false,
  });

  factory AppVersion.fromJson(Map<String, dynamic> json) => AppVersion(
    versionCode: json['version_code']?.toString() ?? '',
    versionName: json['version_name']?.toString() ?? '',
    forceUpdate: json['force_update'] == true,
  );
}
