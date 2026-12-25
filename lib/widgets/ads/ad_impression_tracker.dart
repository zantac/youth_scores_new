import 'package:flutter/widgets.dart';
import 'package:visibility_detector/visibility_detector.dart';
import '../../core/services/api_service.dart';

/// Logs one feed impression for [adId] the first time at least half of [child]
/// is on screen — the same rule as the website's IntersectionObserver
/// (threshold 0.5), so web and Android feed numbers can be compared.
///
/// Logging in initState counted cards the user never saw: a ListView builds
/// rows past the screen edge (cacheExtent), and a card scrolled away and back
/// gets a fresh State and logged again. [slot] names the card's place in the
/// feed (the repeat slots of one ad are separate cards, as on the web); a slot
/// is counted once per app session however often it is rebuilt.
class AdImpressionTracker extends StatelessWidget {
  final int adId;
  final String slot;
  final Widget child;

  const AdImpressionTracker({
    super.key,
    required this.adId,
    required this.slot,
    required this.child,
  });

  static final Set<String> _logged = {};

  String get _key => '$adId@$slot';

  @override
  Widget build(BuildContext context) {
    if (adId <= 0 || _logged.contains(_key)) return child;
    return VisibilityDetector(
      key: ValueKey('ad-impression-$_key'),
      onVisibilityChanged: (info) {
        if (info.visibleFraction >= 0.5 && _logged.add(_key)) {
          ApiService().adImpression(adId, placement: 'feed');
        }
      },
      child: child,
    );
  }
}
