// Stage tabs, mirroring the web `stageTabs` / `currentStageId`. A competition
// whose groups span several stages (say ten first-stage groups, then four in the
// second) gets a tab per stage on its Matches, Standings, Teams and Stats tabs:
// group names repeat across stages, and a later stage at the bottom of a long
// list goes unseen. One stage, or no groups: no tabs.

import 'package:flutter/material.dart';

import '../constants/app_colors.dart';
import '../l10n/app_l10n.dart';
import '../models/competition_data_model.dart';

/// Whether the competition's group tables span more than one stage.
bool hasStageTabs(CompetitionData c) =>
    c.standings.map((b) => b.stageId).whereType<String>().toSet().length > 1;

/// The stages that hold any of [stageIds], in stage order; empty without tabs.
List<StageInfo> stageTabs(CompetitionData c, Iterable<String> stageIds) {
  if (!hasStageTabs(c)) return const [];
  final ids = stageIds.toSet();
  return c.stages.where((s) => ids.contains(s.id)).toList()
    ..sort((a, b) => a.order.compareTo(b.order));
}

/// The stage to open on: the latest one with a fixture, as that is the one
/// being played.
String? currentStageId(List<StageInfo> tabs, List<Match> matches) {
  final withMatches = matches.map((m) => m.stageId).toSet();
  for (final s in tabs.reversed) {
    if (withMatches.contains(s.id)) return s.id;
  }
  return tabs.isEmpty ? null : tabs.first.id;
}

String stageLabel(Map<String, String>? name, int order, L10n l10n) =>
    pickLocale(name, l10n.locale, '${l10n.stage} $order');

/// One chip per stage; with [withAll], a leading «الكل» that selects null.
class StageChipRow extends StatelessWidget {
  final List<StageInfo> stages;
  final String? selected;
  final ValueChanged<String?> onChanged;
  final L10n l10n;
  final bool withAll;

  const StageChipRow({
    super.key,
    required this.stages,
    required this.selected,
    required this.onChanged,
    required this.l10n,
    this.withAll = false,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      color: AppColors.darkBg,
      padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 12),
      child: SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        child: Row(
          children: [
            if (withAll)
              _chip(l10n.isAr ? 'الكل' : 'All', selected == null,
                  () => onChanged(null)),
            for (final s in stages)
              _chip(stageLabel(s.name, s.order, l10n), selected == s.id,
                  () => onChanged(s.id)),
          ],
        ),
      ),
    );
  }

  // Same look as the group filters of the other tabs.
  Widget _chip(String label, bool active, VoidCallback onTap) {
    return Padding(
      padding: const EdgeInsetsDirectional.only(end: 8),
      child: GestureDetector(
        onTap: onTap,
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 200),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
          decoration: BoxDecoration(
            color: active ? AppColors.aqua : Colors.transparent,
            borderRadius: BorderRadius.circular(20),
            border: Border.all(
              color: active ? AppColors.aqua : AppColors.border,
            ),
          ),
          child: Text(
            label,
            style: TextStyle(
              color: active ? AppColors.darkBg : AppColors.teal,
              fontWeight: active ? FontWeight.bold : FontWeight.normal,
              fontSize: 12,
            ),
          ),
        ),
      ),
    );
  }
}
