import 'package:flutter_test/flutter_test.dart';
import 'package:youthscores/core/models/competition_data_model.dart';
import 'package:youthscores/core/models/home_match.dart';
import 'package:youthscores/core/models/search_results.dart';
import 'package:youthscores/core/models/venue_public.dart';
import 'package:youthscores/core/services/notification_service.dart';
import 'package:youthscores/core/utils/arabic_fold.dart';
import 'package:youthscores/screens/venues/venue_detail_screen.dart';

void main() {
  group('nearestDate', () {
    const today = '2026-11-29';
    test('today wins', () {
      expect(nearestDate(['2026-11-20', '2026-11-29', '2026-12-01'], today), '2026-11-29');
    });
    test('a future day wins a tie', () {
      expect(nearestDate(['2026-11-27', '2026-12-01'], today), '2026-12-01');
    });
    test('a closer past day beats a farther future one', () {
      expect(nearestDate(['2026-11-28', '2026-12-05'], today), '2026-11-28');
    });
    test('all past -> the latest; undated ignored; none -> null', () {
      expect(nearestDate(['2025-03-01', '2025-04-01', ''], today), '2025-04-01');
      expect(nearestDate([''], today), isNull);
    });
  });

  test('foldArabic folds spelling variants', () {
    expect(foldArabic('الأميرية'), foldArabic('الاميريه'));
    expect(foldArabic('إستاد'), foldArabic('استاد'));
    expect(foldArabic('مستشفى'), foldArabic('مستشفي'));
  });

  test('match payloads carry venue_id when linked', () {
    final m = Match.fromJson({'match_id': '1', 'venue': 'استاد', 'venue_id': '7'});
    expect(m.venueId, '7');
    expect(Match.fromJson({'match_id': '2', 'venue': 'x', 'venue_id': null}).venueId, isNull);
    final h = HomeMatch.fromJson({'id': '3', 'venue': 'استاد', 'venue_id': '7', 'competition': {}});
    expect(h.venueId, '7');
    expect(h.toMatch().venueId, '7');
  });

  test('VenuePublic parses the venue page payload', () {
    final v = VenuePublic.fromJson({
      'id': 5,
      'name': {'ar': 'استاد السلام', 'en': ''},
      'url': 'https://maps.example',
      'stats': {'matches': 2, 'played': 1, 'goals': 3, 'avg_goals': 3, 'competitions': 1, 'teams': 2},
      'competitions': [
        {'id': 9, 'title': {'ar': 'الدوري', 'en': 'League'}, 'matches': 2,
         'season': {'id': 4, 'name': {'ar': '2026', 'en': '2026'}}},
      ],
      'matches': [
        {'id': '1', 'date': '2026-09-01', 'status': 'upcoming', 'venue': 'استاد السلام',
         'venue_id': '5', 'competition': {'id': 9}},
      ],
    });
    expect(v.getName('ar'), 'استاد السلام');
    expect(v.stats.avgGoals, 3.0);
    expect(v.competitions.single.seasonId, 4);
    expect(v.matches.single.venueId, '5');
  });

  test('search results include venues', () {
    final r = SearchResults.fromJson({
      'venues': [
        {'id': 5, 'name': {'ar': 'استاد', 'en': ''}, 'matches': 12},
      ],
    });
    expect(r.venues.single.matches, 12);
    expect(r.total, 1);
  });

  test('a /venue/<id> link parses to the venue page', () {
    final r = NotificationService.parseDeepLink(Uri.parse('https://www.youthscores.org/venue/12/'));
    expect(r.target, 'venue');
    expect(r.id, '12');
    expect(NotificationService.parseDeepLink(Uri.parse('/venues')).target, 'venues');
  });
}
