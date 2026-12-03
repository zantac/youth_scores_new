import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart';
import '../../core/constants/app_colors.dart';
import '../../core/models/home_match.dart';
import '../../core/models/venue_public.dart';
import '../../core/providers/app_provider.dart';
import '../../core/services/api_service.dart';
import '../../core/utils/date_utils.dart';
import '../../core/utils/safe_launch.dart';
import '../../widgets/match/match_card.dart';
import '../match/match_detail_screen.dart';

/// A ground's page — mirrors the web `/venue/<id>`. Its job: "how many matches are
/// played here on a given day, and who plays here today". The header (name, map
/// button, numbers) stays pinned; matches scroll beneath it as one list grouped
/// by day, every day collapsed to its date + match count except the day nearest
/// today, which opens and is scrolled into view.
class VenueDetailScreen extends StatefulWidget {
  final int venueId;
  const VenueDetailScreen({super.key, required this.venueId});

  @override
  State<VenueDetailScreen> createState() => _VenueDetailScreenState();
}

class _Day {
  final String date;
  final List<HomeMatch> items;
  _Day(this.date, this.items);
}

String _todayStr() {
  final n = DateTime.now();
  return '${n.year.toString().padLeft(4, '0')}-'
      '${n.month.toString().padLeft(2, '0')}-'
      '${n.day.toString().padLeft(2, '0')}';
}

/// The match date closest to today (a future date wins a tie), or null.
String? nearestDate(Iterable<String> dates, String today) {
  final t = DateTime.tryParse(today);
  if (t == null) return null;
  String? best;
  var bestGap = double.infinity;
  for (final d in dates) {
    final dt = DateTime.tryParse(d);
    if (d.isEmpty || dt == null) continue;
    final diff = dt.difference(t).inDays;
    final gap = diff.abs() - (diff >= 0 ? 0.5 : 0.0);  // prefer upcoming on a tie
    if (gap < bestGap) {
      bestGap = gap;
      best = d;
    }
  }
  return best;
}

class _VenueDetailScreenState extends State<VenueDetailScreen> {
  VenuePublic? _v;
  bool _loading = true;
  bool _failed = false;
  int? _season;
  int? _comp;
  final Set<String> _open = {};
  final Map<String, GlobalKey> _dayKeys = {};
  final ScrollController _scroll = ScrollController(keepScrollOffset: false);

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _failed = false;
    });
    try {
      final v = await ApiService().fetchVenue(widget.venueId);
      if (!mounted) return;
      setState(() {
        _v = v;
        _loading = false;
      });
      _focusNearest();
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _failed = true;
        _loading = false;
      });
    }
  }

  List<VenueCompetition> get _comps => (_v?.competitions ?? const [])
      .where((c) => _season == null || c.seasonId == _season)
      .toList();

  /// One group per day, oldest first, kickoff order within a day; undated last.
  List<_Day> get _days {
    final ids = _comps.map((c) => c.id).toSet();
    final byDate = <String, List<HomeMatch>>{};
    for (final m in _v?.matches ?? const <HomeMatch>[]) {
      final cid = int.tryParse(m.competition.id);
      if (_comp != null && cid != _comp) continue;
      if (_season != null && !ids.contains(cid)) continue;
      byDate.putIfAbsent(m.date, () => []).add(m);
    }
    final dates = byDate.keys.toList()
      ..sort((a, b) => a.isEmpty ? 1 : b.isEmpty ? -1 : a.compareTo(b));
    return [
      for (final d in dates)
        _Day(d, byDate[d]!..sort((x, y) =>
            (x.time.isEmpty ? '99' : x.time).compareTo(y.time.isEmpty ? '99' : y.time))),
    ];
  }

  /// Open the day nearest today (only it) and scroll it to the top of the list.
  void _focusNearest() {
    final focus = nearestDate(_days.map((d) => d.date), _todayStr());
    setState(() {
      _open
        ..clear()
        ..addAll([?focus]);
    });
    if (focus == null) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      final ctx = _dayKeys[focus]?.currentContext;
      if (ctx != null) {
        Scrollable.ensureVisible(ctx,
            duration: const Duration(milliseconds: 350), curve: Curves.easeOut);
      }
    });
  }

  void _setFilter({int? season, int? comp, bool seasonChanged = false}) {
    setState(() {
      if (seasonChanged) {
        _season = season;
        _comp = null;  // a competition belongs to one season
      } else {
        _comp = comp;
      }
    });
    _focusNearest();
  }

  @override
  Widget build(BuildContext context) {
    final locale = context.watch<AppProvider>().locale;
    final isAr = locale == 'ar';
    final v = _v;

    return Scaffold(
      appBar: AppBar(
        title: Text(v?.getName(locale) ?? (isAr ? 'ملعب' : 'Venue')),
        actions: [
          if (v != null)
            IconButton(
              icon: const Icon(Icons.share_outlined),
              tooltip: isAr ? 'مشاركة' : 'Share',
              onPressed: () => SharePlus.instance.share(ShareParams(
                  text: '${v.getName(locale)}\nhttps://www.youthscores.org/venue/${v.id}/')),
            ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : (_failed || v == null)
              ? Center(
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    Text(isAr ? 'تعذّر تحميل البيانات' : 'Could not load data',
                        style: TextStyle(color: AppColors.teal)),
                    TextButton(onPressed: _load, child: Text(isAr ? 'إعادة المحاولة' : 'Retry')),
                  ]),
                )
              : Column(
                  children: [
                    _header(v, isAr),  // pinned
                    Expanded(child: _list(v, locale, isAr)),
                  ],
                ),
    );
  }

  Widget _header(VenuePublic v, bool isAr) {
    final s = v.stats;
    final mapUri = safeUri(v.url);
    final bookUri = safeUri(v.whatsappUrl);
    return Container(
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 10),
      decoration: BoxDecoration(
        color: AppColors.cardBg,
        border: Border(bottom: BorderSide(color: AppColors.border)),
      ),
      child: Column(
        children: [
          Row(
            children: [
              Container(
                width: 52,
                height: 52,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: AppColors.aqua.withValues(alpha: 0.1),
                  borderRadius: BorderRadius.circular(14),
                  border: Border.all(color: AppColors.aqua.withValues(alpha: 0.25)),
                ),
                child: const Text('🏟️', style: TextStyle(fontSize: 26)),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(v.getName(isAr ? 'ar' : 'en'),
                        style: TextStyle(
                            color: AppColors.white, fontSize: 17, fontWeight: FontWeight.bold)),
                    const SizedBox(height: 6),
                    Wrap(spacing: 6, runSpacing: 6, children: [
                      if (s.competitions > 0)
                        _chip(isAr ? '${s.competitions} بطولة' : '${s.competitions} competitions'),
                      if (s.teams > 0) _chip(isAr ? '${s.teams} فريق' : '${s.teams} teams'),
                    ]),
                  ],
                ),
              ),
            ],
          ),
          if (mapUri != null || bookUri != null) ...[
            const SizedBox(height: 10),
            Row(children: [
              if (mapUri != null)
                Expanded(
                  child: FilledButton.icon(
                    style: FilledButton.styleFrom(
                      backgroundColor: AppColors.aqua,
                      foregroundColor: AppColors.darkBg,
                      padding: const EdgeInsets.symmetric(vertical: 10),
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                    ),
                    onPressed: () => launchExternal(mapUri),
                    icon: const Icon(Icons.location_on, size: 18),
                    label: Text(isAr ? 'فتح في الخرائط' : 'Open in Maps',
                        style: const TextStyle(fontWeight: FontWeight.bold)),
                  ),
                ),
              if (mapUri != null && bookUri != null) const SizedBox(width: 8),
              // The message is prefilled by the server and tells the manager the
              // booking came through youthscores.
              if (bookUri != null)
                Expanded(
                  child: FilledButton(
                    style: FilledButton.styleFrom(
                      backgroundColor: const Color(0xFF25D366),
                      foregroundColor: Colors.white,
                      padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 8),
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                    ),
                    onPressed: () => launchExternal(bookUri),
                    child: Column(mainAxisSize: MainAxisSize.min, children: [
                      Text(isAr ? '💬 احجز الملعب' : '💬 Book this venue',
                          style: const TextStyle(fontWeight: FontWeight.bold)),
                      if (v.managerName != null)
                        Text(v.managerName!,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(fontSize: 10.5)),
                    ]),
                  ),
                ),
            ]),
          ],
          const SizedBox(height: 10),
          Row(children: [
            _stat('${s.matches}', isAr ? 'مباراة' : 'Matches', AppColors.white),
            _stat('${s.played}', isAr ? 'لُعبت' : 'Played', AppColors.aqua),
            _stat('${s.goals}', isAr ? 'هدف' : 'Goals', AppColors.orange),
            _stat(s.avgGoals?.toString() ?? '—', isAr ? 'هدف/مباراة' : 'Goals/match', AppColors.orange),
          ]),
        ],
      ),
    );
  }

  Widget _chip(String t) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
        decoration: BoxDecoration(
          color: AppColors.darkBg,
          borderRadius: BorderRadius.circular(20),
          border: Border.all(color: AppColors.border),
        ),
        child: Text(t, style: TextStyle(color: AppColors.teal, fontSize: 11)),
      );

  Widget _stat(String v, String label, Color color) => Expanded(
        child: Container(
          margin: const EdgeInsets.symmetric(horizontal: 3),
          padding: const EdgeInsets.symmetric(vertical: 7),
          decoration: BoxDecoration(
            color: AppColors.darkBg,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: AppColors.border),
          ),
          child: Column(children: [
            Text(v, style: TextStyle(color: color, fontSize: 16, fontWeight: FontWeight.w800)),
            const SizedBox(height: 2),
            Text(label, style: TextStyle(color: AppColors.hint, fontSize: 10)),
          ]),
        ),
      );

  Widget _list(VenuePublic v, String locale, bool isAr) {
    final days = _days;
    final today = _todayStr();
    final seasons = <int, String>{};
    for (final c in v.competitions) {
      if (c.seasonId != null) {
        seasons.putIfAbsent(c.seasonId!, () =>
            c.seasonName?[locale] ?? c.seasonName?['ar'] ?? '${c.seasonId}');
      }
    }
    final seasonIds = seasons.keys.toList()..sort((a, b) => b.compareTo(a));
    final showFilters = seasons.length > 1 || v.competitions.length > 1;

    return ListView(
      controller: _scroll,
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 24),
      children: [
        Text(isAr ? 'المباريات حسب اليوم' : 'Matches by day',
            style: TextStyle(color: AppColors.aqua, fontSize: 14, fontWeight: FontWeight.bold)),
        const SizedBox(height: 8),
        if (showFilters) ...[
          Row(children: [
            Expanded(
              child: _dropdown<int?>(
                value: _season,
                items: [
                  DropdownMenuItem(value: null, child: Text(isAr ? 'كل المواسم' : 'All seasons')),
                  for (final id in seasonIds) DropdownMenuItem(value: id, child: Text(seasons[id]!)),
                ],
                onChanged: (x) => _setFilter(season: x, seasonChanged: true),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: _dropdown<int?>(
                value: _comp,
                items: [
                  DropdownMenuItem(value: null, child: Text(isAr ? 'كل البطولات' : 'All competitions')),
                  for (final c in _comps)
                    DropdownMenuItem(
                        value: c.id,
                        child: Text('${c.getTitle(locale)} (${c.matches})',
                            overflow: TextOverflow.ellipsis)),
                ],
                onChanged: (x) => _setFilter(comp: x),
              ),
            ),
          ]),
          const SizedBox(height: 10),
        ],
        if (days.isEmpty)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 40),
            child: Center(
              child: Text(isAr ? 'لا توجد مباريات على هذا الملعب' : 'No matches at this venue',
                  style: TextStyle(color: AppColors.hint)),
            ),
          ),
        for (final d in days) _dayGroup(d, today, locale, isAr),
      ],
    );
  }

  Widget _dropdown<T>({
    required T value,
    required List<DropdownMenuItem<T>> items,
    required ValueChanged<T?> onChanged,
  }) =>
      Container(
        padding: const EdgeInsets.symmetric(horizontal: 10),
        decoration: BoxDecoration(
          color: AppColors.cardBg,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: AppColors.border),
        ),
        child: DropdownButtonHideUnderline(
          child: DropdownButton<T>(
            value: value,
            isExpanded: true,
            dropdownColor: AppColors.cardBg,
            style: TextStyle(color: AppColors.white, fontSize: 12),
            items: items,
            onChanged: onChanged,
          ),
        ),
      );

  Widget _dayGroup(_Day d, String today, String locale, bool isAr) {
    final key = _dayKeys.putIfAbsent(d.date, () => GlobalKey());
    final open = _open.contains(d.date);
    final isToday = d.date == today;
    final past = d.date.isNotEmpty && d.date.compareTo(today) < 0;
    final n = d.items.length;
    return Padding(
      key: key,
      padding: const EdgeInsets.only(bottom: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Material(
            color: isToday ? AppColors.aqua.withValues(alpha: 0.1) : AppColors.cardBg,
            borderRadius: BorderRadius.circular(12),
            child: InkWell(
              borderRadius: BorderRadius.circular(12),
              onTap: () => setState(() => open ? _open.remove(d.date) : _open.add(d.date)),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 11),
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(
                      color: isToday ? AppColors.aqua.withValues(alpha: 0.5) : AppColors.border),
                ),
                child: Row(children: [
                  Expanded(
                    child: Text(
                      d.date.isEmpty
                          ? (isAr ? 'موعد غير محدد' : 'Date TBD')
                          : AppDateUtils.formatMatchDate(d.date, locale),
                      style: TextStyle(
                        color: isToday ? AppColors.aqua : past ? AppColors.hint : AppColors.white,
                        fontSize: 13,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
                  ),
                  Text(isAr ? '$n مباراة' : '$n ${n == 1 ? 'match' : 'matches'}',
                      style: TextStyle(color: AppColors.teal, fontSize: 11)),
                  const SizedBox(width: 6),
                  AnimatedRotation(
                    turns: open ? 0.25 : 0,
                    duration: const Duration(milliseconds: 150),
                    child: Icon(isAr ? Icons.chevron_left : Icons.chevron_right,
                        color: AppColors.hint, size: 18),
                  ),
                ]),
              ),
            ),
          ),
          if (open)
            for (final m in d.items) ...[
              Padding(
                padding: const EdgeInsets.only(top: 8, left: 4, right: 4, bottom: 2),
                child: Text('🏆 ${m.competition.getTitle(locale)}',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(color: AppColors.hint, fontSize: 10)),
              ),
              MatchCard(
                match: m.toMatch(),
                homeTeam: m.homeTeam?.toTeam(),
                awayTeam: m.awayTeam?.toTeam(),
                locale: locale,
                // Already on this venue's page — don't link the venue to itself.
                linkVenue: false,
                onTap: () => Navigator.push(
                  context,
                  MaterialPageRoute(builder: (_) => MatchDetailScreen(matchId: m.id)),
                ),
              ),
            ],
        ],
      ),
    );
  }
}
