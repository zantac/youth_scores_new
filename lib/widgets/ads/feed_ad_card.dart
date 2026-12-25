import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import '../../core/constants/app_colors.dart';
import '../../core/models/config_model.dart';
import '../../core/services/api_service.dart';
import '../../core/utils/cloudinary.dart';
import '../../core/utils/safe_launch.dart';
import 'ad_impression_tracker.dart';

/// A native sponsored card shown inline in the home feed as a flush 2:1 image,
/// styled to blend in with the match cards around it. Logs a feed impression
/// once it is actually seen (see [AdImpressionTracker]) and a feed click when
/// tapped.
class FeedAdCard extends StatelessWidget {
  final AdItem ad;

  /// This card's place in the feed, so each repeat slot counts once.
  final String slot;
  const FeedAdCard({super.key, required this.ad, required this.slot});

  void _open() {
    if (ad.id > 0) {
      ApiService().adClick(ad.id, placement: 'feed');
    }
    launchExternal(adDestUri(ad));
  }

  @override
  Widget build(BuildContext context) {
    final hasImage = ad.image != null && ad.image!.startsWith('http');

    return AdImpressionTracker(
      adId: ad.id,
      slot: slot,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 2),
        child: Material(
          color: AppColors.cardBg,
          borderRadius: BorderRadius.circular(12),
          clipBehavior: Clip.antiAlias,
          child: InkWell(
            onTap: _open,
            child: hasImage
                // Purpose-built 2:1 creative, rendered flush like a match card.
                ? AspectRatio(
                    aspectRatio: 2,
                    child: CachedNetworkImage(
                      imageUrl: cloudinaryUrl(ad.image!, width: 800),
                      fit: BoxFit.cover,
                      errorWidget: (_, _, _) => const SizedBox.shrink(),
                    ),
                  )
                : Padding(
                    padding: const EdgeInsets.fromLTRB(12, 16, 12, 16),
                    child: Text(
                      ad.name,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        color: AppColors.white,
                        fontSize: 14,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
                  ),
          ),
        ),
      ),
    );
  }
}
