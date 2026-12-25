import 'dart:async';
import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:scrollable_positioned_list/scrollable_positioned_list.dart';
import '../../core/constants/app_colors.dart';
import '../../core/l10n/app_l10n.dart';
import '../../core/models/competition_data_model.dart';
import '../../core/models/config_model.dart';
import '../../core/models/follows.dart';
import '../../core/models/home_match.dart';
import '../../core/utils/cloudinary.dart';
import '../../core/providers/app_provider.dart';
import '../../core/services/api_service.dart';
import '../../core/utils/ad_pick.dart';
import '../../core/utils/date_utils.dart';
import '../../core/utils/group_utils.dart';
import '../../widgets/ads/feed_ad_card.dart';
import '../../widgets/ads/feed_ad_rail.dart';
import '../../widgets/common/rate_prompt.dart';
import '../../widgets/match/match_card.dart';
import '../ads/ad_interstitial_screen.dart';
import '../competition/competition_data_screen.dart';
import '../match/match_detail_screen.dart';
import '../news/news_detail_screen.dart';
import '../info/about_screen.dart';

class HomeTab extends StatefulWidget {
  final VoidCallback onGoToCompetitions;
  final VoidCallback onGoToNews;

  const HomeTab({
    super.key,
    required this.onGoToCompetitions,
    required this.onGoToNews,
  });

  @override
  State<HomeTab> createState() => _HomeTabState();
}

const int _kStep = 120; // matches pulled per direction per "load more"

class _HomeTabState extends State<HomeTab> with WidgetsBindingObserver {
  final _api = ApiService();
  final ItemScrollController _itemCtrl = ItemScrollController();
  final ItemPositionsListener _itemPos = ItemPositionsListener.create();
  // The day named by the floating chip in the list's upper corner: the day being
  // scrolled through once its big header has gone off the top. Null hides it.
  final ValueNotifier<String?> _floatDate = ValueNotifier<String?>(null);
  // "Back to today": which way the landing row lies while it's off screen
  // (-1 above, 1 below); 0 = on screen or nothing to land on, button hidden.
  final ValueNotifier<int> _todayDir = ValueNotifier<int>(0);
  int? _anchorIdx; // the landing row, recomputed with the rows
  // When the matches were last fetched, for the "updated N min ago" note.
  DateTime? _updatedAt;

  List<HomeMatch> _past = [];   // strictly before today, desc from server
  List<HomeMatch> _future = []; // today and later, asc from server
  bool _loading = true;
  bool _error = false;
  int _pastLimit = _kStep;
  int _futureLimit = _kStep;
  bool _didScroll = false;
  String? _slotStartId; // the match feed ads count from (see _buildRows)
  // Settle window after landing on the nearest match (like the tla3bny feed):
  // config-driven rows (ads) can arrive just after the jump and shift the list,
  // so for a moment we re-pin the anchor whenever its row index moves — until
  // the user touches the list.
  DateTime? _settleUntil;
  int? _pinnedIndex;
  static const _kSettle = Duration(milliseconds: 1500);
  // Home feed tab: false = All (every competition/team), true = Favourites
  // (only followed competitions/teams). Defaults to All.
  bool _favOnly = false;
  String? _restoreDate;
  List<_Row> _rows = const [];
  AdItem? _feedAd; // banner (2:1) sponsored card, picked once per session
  List<AdItem> _squareAds = const []; // 1:1 tiles grouped into one horizontal rail

  Timer? _pollTimer;
  static const _kPollInterval = Duration(seconds: 45);

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _load();
    _startPolling();
    _itemPos.itemPositions.addListener(_updateFloatDate);
    // Ask an engaged user to rate the app once the home screen has settled.
    // The custom prompt self-gates (launch count + cooldown) and no-ops
    // otherwise; on accept it opens the Play listing (reliable, unlike Google's
    // quota-limited native card).
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      maybeShowRatePrompt(context, isAr: context.read<AppProvider>().locale == 'ar');
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _pollTimer?.cancel();
    _itemPos.itemPositions.removeListener(_updateFloatDate);
    _floatDate.dispose();
    _todayDir.dispose();
    super.dispose();
  }

  void _updateTodayDir(Iterable<ItemPosition> visible) {
    final a = _anchorIdx;
    var dir = 0;
    if (a != null) {
      var lo = visible.first.index, hi = lo;
      for (final p in visible) {
        if (p.index < lo) lo = p.index;
        if (p.index > hi) hi = p.index;
      }
      if (a < lo) dir = -1;
      if (a > hi) dir = 1;
    }
    if (_todayDir.value != dir) _todayDir.value = dir;
  }

  void _backToToday() {
    final i = _anchorIdx;
    if (i == null || !_itemCtrl.isAttached) return;
    _itemCtrl.scrollTo(
      index: i,
      duration: const Duration(milliseconds: 450),
      curve: Curves.easeInOutCubic,
    );
  }

  /// Point the floating chip at the day of the topmost visible row, but only once
  /// that day's header has scrolled off; hide it above the first day and over the
  /// news and footer below the feed.
  void _updateFloatDate() {
    final visible = _itemPos.itemPositions.value
        .where((p) => p.itemTrailingEdge > 0 && p.itemLeadingEdge < 1 && p.index < _rows.length);
    if (visible.isEmpty) return;
    _updateTodayDir(visible);
    final top = visible.reduce((a, b) => a.index < b.index ? a : b);
    String? date;
    final row = _rows[top.index];
    if (row is! _NewsHeaderRow && row is! _NewsRow && row is! _FooterRow) {
      // A header still (mostly) on screen needs no chip.
      final headerShowing = row is _DateRow && top.itemTrailingEdge > 0.04;
      if (!headerShowing) {
        for (var i = top.index; i >= 0; i--) {
          final r = _rows[i];
          if (r is _DateRow) {
            date = r.date;
            break;
          }
        }
      }
    }
    if (_floatDate.value != date) _floatDate.value = date;
  }

  // Live scores: while a today fixture is still unfinished, quietly re-fetch
  // every 45s — no spinner, no scroll jump — so the home list stays current
  // without a manual pull. Polling pauses in the background and resumes (with an
  // immediate refresh) when the app returns to the foreground.
  void _startPolling() {
    _pollTimer ??= Timer.periodic(_kPollInterval, (_) {
      if (_hasUnfinishedTodayMatch) _silentRefresh();
    });
  }

  bool get _hasUnfinishedTodayMatch {
    final today = _today;
    return _future.any(
        (m) => m.date == today && m.status.toLowerCase() != 'completed');
  }

  Future<void> _silentRefresh() async {
    try {
      final res = await Future.wait([
        _api.fetchAllMatches(from: _today, order: 'asc', limit: _futureLimit),
        _api.fetchAllMatches(to: _yesterday, order: 'desc', limit: _pastLimit),
      ]);
      if (!mounted) return;
      // Update scores in place; deliberately no _scheduleScroll() so the user's
      // viewport stays put.
      setState(() { _future = res[0]; _past = res[1]; _updatedAt = DateTime.now(); });
    } catch (_) {/* keep what we have */}
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _startPolling();
      _silentRefresh();
    } else if (state == AppLifecycleState.paused) {
      _pollTimer?.cancel();
      _pollTimer = null;
    }
  }

  String _ymd(DateTime d) =>
      '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
  String get _today => _ymd(DateTime.now());
  String get _yesterday => _ymd(DateTime.now().subtract(const Duration(days: 1)));

  Future<void> _load() async {
    setState(() { _loading = true; _error = false; });
    try {
      final res = await Future.wait([
        _api.fetchAllMatches(from: _today, order: 'asc', limit: _futureLimit),
        _api.fetchAllMatches(to: _yesterday, order: 'desc', limit: _pastLimit),
      ]);
      if (!mounted) return;
      setState(() {
        _future = res[0]; _past = res[1]; _loading = false;
        _updatedAt = DateTime.now();
      });
      _scheduleScroll();
    } catch (_) {
      if (!mounted) return;
      setState(() { _error = true; _loading = false; });
    }
  }

  Future<void> _loadOlder() async {
    // Keep the viewport steady: after older matches prepend, jump back to the
    // date that was previously on top.
    _restoreDate = _ascending.isNotEmpty ? _ascending.first.date : null;
    setState(() => _pastLimit += _kStep);
    try {
      final p = await _api.fetchAllMatches(to: _yesterday, order: 'desc', limit: _pastLimit);
      if (!mounted) return;
      setState(() => _past = p);
      _scheduleScroll();
    } catch (_) {/* keep what we have */}
  }

  Future<void> _loadNewer() async {
    setState(() => _futureLimit += _kStep);
    try {
      final f = await _api.fetchAllMatches(from: _today, order: 'asc', limit: _futureLimit);
      if (!mounted) return;
      setState(() => _future = f);
    } catch (_) {/* keep what we have */}
  }

  // Oldest → nearest(today) → newest.
  List<HomeMatch> get _ascending => [..._past.reversed, ..._future];
  bool get _hasMoreOlder => _past.length >= _pastLimit;
  bool get _hasMoreNewer => _future.length >= _futureLimit;

  // Land on today if present, else the nearest upcoming, else the most recent.
  String? get _anchorDate =>
      _future.isNotEmpty ? _future.first.date : (_past.isNotEmpty ? _past.first.date : null);

  void _scheduleScroll() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_itemCtrl.isAttached) return;
      final restore = _restoreDate;
      if (restore != null) {
        _restoreDate = null;
        final i = _dateIndex(restore);
        if (i != null) _itemCtrl.jumpTo(index: i);
        return;
      }
      if (_didScroll) return;
      final i = _anchorScrollIndex();
      if (i != null) {
        _didScroll = true;
        _itemCtrl.jumpTo(index: i);
        _pinnedIndex = i;
        _settleUntil = DateTime.now().add(_kSettle);
      }
    });
  }

  /// During the settle window, keep the anchor match on top if rows above it
  /// changed (e.g. a feed ad row was inserted once the config loaded).
  void _repinIfSettling() {
    final until = _settleUntil;
    if (until == null) return;
    if (DateTime.now().isAfter(until)) {
      _settleUntil = null;
      return;
    }
    final i = _anchorScrollIndex();
    if (i == null || i == _pinnedIndex) return;
    _pinnedIndex = i;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && _itemCtrl.isAttached && _settleUntil != null) {
        _itemCtrl.jumpTo(index: i);
      }
    });
  }

  int? _dateIndex(String date) {
    for (var i = 0; i < _rows.length; i++) {
      final r = _rows[i];
      if (r is _DateRow && r.date == date) return i;
    }
    return null;
  }

  // The single match to land on: one that's live right now, else the next about
  // to kick off, else (everything played) the most recent. Mirrors the web home
  // feed — lands on the match nearest in time, not merely the top of today. Read
  // straight off the built rows so it matches exactly what's shown (same filter
  // on the Favourites tab, same kickoff order).
  String? _anchorMatchId() => _landingId([
        for (final r in _rows)
          if (r is _MatchRow) r.m,
      ]);

  // The landing match among [ordered] (display order): live, else next up, else
  // the most recent.
  String? _landingId(List<HomeMatch> ordered) {
    if (ordered.isEmpty) return null;
    for (final m in ordered) {
      if (m.status.toLowerCase() == 'live') return m.id;
    }
    final now = DateTime.now();
    for (final m in ordered) {
      if (!_kickoff(m).isBefore(now)) return m.id; // kickoff at/after now
    }
    return ordered.last.id;
  }

  // A match's kickoff as a local DateTime, for picking the one nearest to now. A
  // timeless (TBD) fixture is pinned to end-of-day so it never counts as the next
  // kickoff ahead of a real one; a dateless match sorts to the very end.
  DateTime _kickoff(HomeMatch m) {
    if (m.date.isEmpty) return DateTime(9999);
    final t = AppDateUtils.isKickoffTbd(m.time) ? '23:59' : m.time;
    return DateTime.tryParse('${m.date}T$t:00') ?? DateTime(9999);
  }

  // The row to scroll to: the anchor match's row, pulled up to include the
  // competition / group headers printed right above it so the match keeps its
  // context — but NOT the day header: landing on the date pushed the match
  // itself down the screen (the tla3bny feed anchors the same way). Falls back
  // to the anchor date's header when there's no match to land on.
  int? _anchorScrollIndex() {
    final id = _anchorMatchId();
    if (id == null) {
      final a = _anchorDate;
      return a == null ? null : _dateIndex(a);
    }
    var mi = -1;
    for (var i = 0; i < _rows.length; i++) {
      final r = _rows[i];
      if (r is _MatchRow && r.m.id == id) {
        mi = i;
        break;
      }
    }
    if (mi < 0) return null;
    var start = mi;
    while (start > 0 && (_rows[start - 1] is _CompRow || _rows[start - 1] is _GroupRow)) {
      start--;
    }
    return start;
  }

  /// Match ids an inline ad unit renders after, given its 1-based slot [position]
  /// and optional [repeat], counted from [startId] (the match the feed lands on,
  /// which counts as 1) downward, so it sits in the natural forward-scroll path.
  /// Counting from the top of the day put the ad above the screen once the feed
  /// began landing on the nearest match further down. Shared by the banner card
  /// and the square rail so the two placements behave identically. Falls back to
  /// the last match when there are fewer than [position] from the start.
  Set<String> _slotIds(
      List<HomeMatch> matches, String? startId, int position, int repeat) {
    final ids = <String>{};
    if (startId == null) return ids;
    final n = position < 1 ? 1 : position;
    final r = repeat > 0 ? repeat : 0;
    var count = 0;
    var started = false;
    String? lastId;
    for (final m in matches) {
      if (!started && m.id != startId) continue; // skip matches above the start
      started = true;
      lastId = m.id;
      count++;
      if (count == n || (r != 0 && count > n && (count - n) % r == 0)) {
        ids.add(m.id);
      }
    }
    if (ids.isEmpty && lastId != null) ids.add(lastId); // fewer than N: show once
    return ids;
  }

  /// Order each day's matches by kickoff time ascending; fixtures whose time
  /// isn't set yet (empty, or the backend's midnight 00:00 sentinel) sink to
  /// the bottom of their day. Cross-day order (the incoming ascending-by-date
  /// list) is preserved. Dart's List.sort isn't guaranteed stable, so the
  /// original index breaks ties — equal times and the whole TBD cluster keep
  /// the server order (match_date, id).
  List<HomeMatch> _sortedByKickoff(List<HomeMatch> matches) {
    final byDate = <String, List<int>>{};
    final dateOrder = <String>[];
    for (var i = 0; i < matches.length; i++) {
      final d = matches[i].date;
      final bucket = byDate[d];
      if (bucket == null) {
        byDate[d] = [i];
        dateOrder.add(d);
      } else {
        bucket.add(i);
      }
    }
    final out = <HomeMatch>[];
    for (final d in dateOrder) {
      final idx = byDate[d]!;
      idx.sort((a, b) {
        final aNo = AppDateUtils.isKickoffTbd(matches[a].time);
        final bNo = AppDateUtils.isKickoffTbd(matches[b].time);
        if (aNo || bNo) return aNo == bNo ? a - b : (aNo ? 1 : -1); // TBD last
        final cmp = matches[a].time.compareTo(matches[b].time);
        return cmp != 0 ? cmp : a - b;
      });
      for (final i in idx) {
        out.add(matches[i]);
      }
    }
    return out;
  }

  List<_Row> _buildRows(
    List<NewsItem> news, {
    required bool favOnly,
    required bool hasFollows,
    required List<HomeMatch> matches,
  }) {
    // The banner now lives in HomeTopBar above every tab, so the feed no longer
    // carries its own banner row.
    final rows = <_Row>[];

    if (favOnly && !hasFollows) {
      // Favourites tab with nothing followed yet: a prompt, shown immediately.
      rows.add(const _FavEmptyRow());
    } else if (_loading && matches.isEmpty) {
      rows.add(const _MsgRow(loading: true));
    } else if (_error && matches.isEmpty) {
      rows.add(const _MsgRow(error: true));
    } else if (matches.isEmpty) {
      // On the Favourites tab the user's matches may just be outside the loaded
      // window, so keep the load-more buttons available to widen it.
      rows.add(_MsgRow(favEmpty: favOnly));
      if (favOnly && _hasMoreOlder) rows.add(const _LoadRow(older: true));
      if (favOnly && _hasMoreNewer) rows.add(const _LoadRow(older: false));
    } else {
      if (_hasMoreOlder) rows.add(const _LoadRow(older: true));
      // Within each day, lay matches out as one flat list ordered by kickoff
      // time; the header-on-change loop below then re-prints a competition /
      // group header only when it changes. Compute ad slots off the same sorted
      // list so placement matches the rendered order.
      final sorted = _sortedByKickoff(matches);
      // Ads count from the landing match, frozen once the feed has landed so a
      // later poll (a match ending moves the landing match on) doesn't move them
      // under the reader. A tab switch or pull-to-refresh re-lands (_didScroll
      // false), so the start is taken afresh then.
      if (!_didScroll ||
          _slotStartId == null ||
          !sorted.any((m) => m.id == _slotStartId)) {
        _slotStartId = _landingId(sorted);
      }
      // Banner placed by its own position/repeat; the square rail placed as one
      // unit by its lead (highest-weight) tile's. Both sit in the feed loop, so
      // they appear on the Favourites tab too (matches is already filtered there).
      final bannerAfterIds = _feedAd != null
          ? _slotIds(sorted, _slotStartId, _feedAd!.feedPosition,
              _feedAd!.feedRepeat ?? 0)
          : const <String>{};
      final railAfterIds = _squareAds.isNotEmpty
          ? _slotIds(sorted, _slotStartId, _squareAds.first.feedPosition,
              _squareAds.first.feedRepeat ?? 0)
          : const <String>{};
      // Matches per day, shown under each day's header.
      final perDay = <String, int>{};
      for (final m in sorted) {
        perDay[m.date] = (perDay[m.date] ?? 0) + 1;
      }
      String? date;
      String? comp;
      String? group;
      String? stage;
      for (final m in sorted) {
        // Several stages restart their groups, so the header names the stage
        // too, e.g. «سوبر القاهرة · المجموعة الرابعة». Compared by its Arabic
        // name; the row keeps both and picks the language when drawn.
        final mStage = pickLocale(m.stageName, 'ar');
        if (m.date != date) {
          date = m.date;
          comp = null;
          group = null;
          stage = null;
          rows.add(_DateRow(m.date, m.date == _today, perDay[m.date]!));
        }
        if (m.competition.id != comp) {
          comp = m.competition.id;
          group = null;
          stage = null;
          rows.add(_CompRow(m.competition));
        }
        // One group header above its matches, instead of a per-card label.
        if (m.group != group || mStage != stage) {
          group = m.group;
          stage = mStage;
          if (m.group.isNotEmpty || mStage.isNotEmpty) {
            rows.add(_GroupRow(m.group, m.stageName));
          }
        }
        rows.add(_MatchRow(m));
        // Native sponsored units after the Nth match (and every R after) counted
        // from the anchor date, so they sit in the natural downward-scroll path.
        if (_feedAd != null && bannerAfterIds.contains(m.id)) {
          rows.add(_AdRow(_feedAd!, 'after-${m.id}'));
        }
        if (_squareAds.isNotEmpty && railAfterIds.contains(m.id)) {
          rows.add(_RailRow(_squareAds, 'after-${m.id}'));
        }
      }
      if (_hasMoreNewer) rows.add(const _LoadRow(older: false));
    }

    // Latest news + footer trail the feed, mirroring the website home order.
    rows.add(const _NewsHeaderRow());
    if (news.isEmpty) {
      rows.add(const _MsgRow(news: true));
    } else {
      for (final n in news.take(3)) {
        rows.add(_NewsRow(n));
      }
    }
    rows.add(const _FooterRow());
    return rows;
  }

  @override
  Widget build(BuildContext context) {
    final provider = context.watch<AppProvider>();
    final locale = provider.locale;
    // Feed-placement ads, split by creative shape. Banner: one weighted pick,
    // stable across rebuilds within a session. Square: all tiles for the rail,
    // ordered highest-weight first (deterministic, so recomputed each build).
    final feedAds = provider.config?.ads
            .where((a) => a.isLive && a.showsOn('feed'))
            .toList() ??
        const <AdItem>[];
    _feedAd ??= weightedPickAd(
        feedAds.where((a) => a.format != 'square').toList());
    _squareAds = feedAds.where((a) => a.format == 'square').toList()
      ..sort((a, b) {
        final bw = b.weight > 0 ? b.weight : 1;
        final aw = a.weight > 0 ? a.weight : 1;
        final c = bw.compareTo(aw);
        return c != 0 ? c : a.id.compareTo(b.id);
      });

    // Followed competitions/teams → the Favourites filter.
    final favComps = provider.followedComps.map((c) => c.id).toSet();
    final favTeams = provider.followedTeams.map((t) => t.id).toSet();
    final hasFollows = favComps.isNotEmpty || favTeams.isNotEmpty;
    final matches = _favOnly
        ? _ascending
            .where((m) =>
                favComps.contains(m.competition.id) ||
                (m.homeTeam != null && favTeams.contains(m.homeTeam!.id)) ||
                (m.awayTeam != null && favTeams.contains(m.awayTeam!.id)))
            .toList()
        : _ascending;
    _rows = _buildRows(
      provider.config?.news ?? const [],
      favOnly: _favOnly,
      hasFollows: hasFollows,
      matches: matches,
    );
    _anchorIdx = _anchorScrollIndex();
    _repinIfSettling();

    return Column(
      children: [
        _buildTabBar(locale),
        Expanded(
          child: RefreshIndicator(
            onRefresh: () async {
              _didScroll = false;
              await _load();
            },
            color: AppColors.aqua,
            // The user dragging the list ends the settle window at once, so a
            // late re-pin never yanks the view out from under their finger.
            child: NotificationListener<UserScrollNotification>(
              onNotification: (_) {
                _settleUntil = null;
                return false;
              },
              child: Stack(children: [
                ScrollablePositionedList.builder(
                  itemScrollController: _itemCtrl,
                  itemPositionsListener: _itemPos,
                  physics: const AlwaysScrollableScrollPhysics(),
                  itemCount: _rows.length,
                  itemBuilder: (ctx, i) => _rowWidget(ctx, _rows[i], locale, provider),
                ),
                // Back to today, while the landing match is off screen.
                Positioned(
                  left: 0,
                  right: 0,
                  bottom: 16,
                  child: ValueListenableBuilder<int>(
                    valueListenable: _todayDir,
                    builder: (_, dir, _) => dir == 0
                        ? const SizedBox.shrink()
                        : Center(
                            child: Material(
                              color: AppColors.aqua,
                              borderRadius: BorderRadius.circular(20),
                              elevation: 4,
                              child: InkWell(
                                borderRadius: BorderRadius.circular(20),
                                onTap: _backToToday,
                                child: Padding(
                                  padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 9),
                                  child: Text(
                                    '${dir < 0 ? '↑' : '↓'} ${locale == 'ar' ? 'العودة لليوم' : 'Back to today'}',
                                    style: TextStyle(
                                      color: AppColors.darkBg,
                                      fontWeight: FontWeight.bold,
                                      fontSize: 12,
                                    ),
                                  ),
                                ),
                              ),
                            ),
                          ),
                  ),
                ),
                // Floating day chip, upper corner (the end side, as on the web).
                PositionedDirectional(
                  top: 6,
                  end: 12,
                  child: IgnorePointer(
                    child: ValueListenableBuilder<String?>(
                      valueListenable: _floatDate,
                      builder: (_, d, _) => AnimatedOpacity(
                        opacity: d == null ? 0 : 1,
                        duration: const Duration(milliseconds: 150),
                        child: d == null
                            ? const SizedBox.shrink()
                            : _FloatingDateChip(
                                label: AppDateUtils.formatMatchDate(d, locale)),
                      ),
                    ),
                  ),
                ),
              ]),
            ),
          ),
        ),
      ],
    );
  }

  // All vs ⭐ Favourites. Lives above the scrolling list (in the Column), so it
  // is always visible without scrolling — the native equivalent of the web's
  // sticky tab bar.
  Widget _buildTabBar(String locale) {
    final isAr = locale == 'ar';
    Widget tab(bool fav, String label) {
      final selected = _favOnly == fav;
      return Expanded(
        child: GestureDetector(
          onTap: () {
            if (_favOnly == fav) return;
            setState(() { _favOnly = fav; _didScroll = false; });
            _scheduleScroll();
          },
          child: Container(
            margin: const EdgeInsets.symmetric(horizontal: 4),
            padding: const EdgeInsets.symmetric(vertical: 9),
            decoration: BoxDecoration(
              color: selected ? AppColors.aqua : AppColors.cardBg,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(
                  color: selected ? Colors.transparent : AppColors.border),
            ),
            child: Text(
              label,
              textAlign: TextAlign.center,
              style: TextStyle(
                color: selected ? AppColors.darkBg : AppColors.teal,
                fontWeight: FontWeight.bold,
                fontSize: 12,
              ),
            ),
          ),
        ),
      );
    }

    return Container(
      color: AppColors.darkBg,
      padding: const EdgeInsets.fromLTRB(8, 8, 8, 4),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        Row(children: [
          tab(false, isAr ? 'الكل' : 'All'),
          tab(true, isAr ? '⭐ المفضلة' : '⭐ Favourites'),
        ]),
        // When the list was last updated; pull down on the list to refresh.
        if (_updatedAt != null)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: _UpdatedAgo(at: _updatedAt!, isAr: isAr),
          ),
      ]),
    );
  }

  Widget _rowWidget(BuildContext ctx, _Row r, String locale, AppProvider provider) {
    final l10n = L10n(locale);
    final isAr = locale == 'ar';

    if (r is _FavEmptyRow) {
      return _FavEmptyCard(isAr: isAr);
    }
    if (r is _MsgRow) {
      if (r.loading) return _LoadingCard();
      final msg = r.error
          ? (isAr ? 'تعذر تحميل المباريات' : 'Could not load matches')
          : r.news
              ? l10n.noNews
              : r.favEmpty
                  ? (isAr
                      ? 'لا توجد مباريات لمتابعاتك في هذه الفترة'
                      : 'No matches for your favourites in this range')
                  : l10n.noMatches;
      return _EmptyCard(message: msg);
    }
    if (r is _LoadRow) {
      final label = r.older
          ? (isAr ? '↑ مباريات أقدم' : '↑ Older matches')
          : (isAr ? '↓ مباريات أحدث' : '↓ Newer matches');
      return Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
        child: OutlinedButton(
          onPressed: r.older ? _loadOlder : _loadNewer,
          style: OutlinedButton.styleFrom(
            foregroundColor: AppColors.aqua,
            side: BorderSide(color: AppColors.aqua.withValues(alpha: 0.4)),
            minimumSize: const Size.fromHeight(44),
          ),
          child: Text(label, style: const TextStyle(fontWeight: FontWeight.bold)),
        ),
      );
    }
    if (r is _DateRow) {
      // Big day divider: the day's name with its match count below.
      final dash = Text('—',
          style: TextStyle(color: AppColors.hint, fontSize: 20));
      return Padding(
        padding: const EdgeInsets.fromLTRB(12, 14, 12, 8),
        child: Container(
          width: double.infinity,
          padding: const EdgeInsets.symmetric(vertical: 20, horizontal: 12),
          decoration: BoxDecoration(
            color: AppColors.cardBg.withValues(alpha: 0.6),
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: AppColors.border),
          ),
          child: Column(children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                dash,
                const SizedBox(width: 10),
                Flexible(
                  child: Text(
                    AppDateUtils.formatMatchDate(r.date, locale),
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      color: r.isToday ? AppColors.aqua : AppColors.white,
                      fontWeight: FontWeight.w800,
                      fontSize: 22,
                    ),
                  ),
                ),
                const SizedBox(width: 10),
                dash,
              ],
            ),
            const SizedBox(height: 6),
            Text(
              _matchCountLabel(r.count, isAr),
              style: TextStyle(color: AppColors.hint, fontSize: 12),
            ),
          ]),
        ),
      );
    }
    if (r is _CompRow) {
      final following = provider.isFollowingComp(r.comp.id);
      return Padding(
        padding: const EdgeInsets.fromLTRB(12, 6, 12, 4),
        child: InkWell(
          onTap: () => _openCompetition(ctx, r.comp, locale),
          borderRadius: BorderRadius.circular(12),
          child: Container(
            padding: const EdgeInsets.fromLTRB(12, 4, 4, 4),
            decoration: BoxDecoration(
              color: AppColors.cardBg,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: AppColors.aqua.withValues(alpha: 0.3)),
            ),
            child: Row(children: [
              const Text('🏆', style: TextStyle(fontSize: 15)),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  r.comp.getTitle(locale),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    color: AppColors.aqua,
                    fontWeight: FontWeight.bold,
                    fontSize: 12,
                  ),
                ),
              ),
              IconButton(
                visualDensity: VisualDensity.compact,
                padding: EdgeInsets.zero,
                constraints: const BoxConstraints(minWidth: 36, minHeight: 36),
                icon: Icon(following ? Icons.star : Icons.star_border,
                    color: following ? AppColors.orange : AppColors.hint, size: 20),
                tooltip: following ? (isAr ? 'إلغاء المتابعة' : 'Unfollow') : (isAr ? 'متابعة' : 'Follow'),
                onPressed: () => provider.toggleFollowComp(FollowedComp(
                    id: r.comp.id, title: r.comp.title, dataUrl: r.comp.dataUrl)),
              ),
              Icon(Icons.chevron_right, color: AppColors.aqua, size: 18),
            ]),
          ),
        ),
      );
    }
    if (r is _GroupRow) {
      return Padding(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 2),
        child: Row(children: [
          Text(
            [
              if (pickLocale(r.stageName, locale).isNotEmpty) pickLocale(r.stageName, locale),
              if (r.group.isNotEmpty) groupLabel(r.group, locale),
            ].join(' · '),
            style: TextStyle(
              color: AppColors.teal,
              fontWeight: FontWeight.w600,
              fontSize: 11,
            ),
          ),
          const SizedBox(width: 8),
          Expanded(child: Container(height: 1, color: AppColors.border)),
        ]),
      );
    }
    if (r is _MatchRow) {
      final m = r.m;
      return Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 2),
        child: MatchCard(
          match: m.toMatch(),
          homeTeam: m.homeTeam?.toTeam(),
          awayTeam: m.awayTeam?.toTeam(),
          locale: locale,
          onTap: () => Navigator.push(
            ctx,
            MaterialPageRoute(builder: (_) => MatchDetailScreen(matchId: m.id)),
          ),
        ),
      );
    }
    if (r is _AdRow) {
      return FeedAdCard(ad: r.ad, slot: r.slot);
    }
    if (r is _RailRow) {
      return FeedAdRail(ads: r.ads, slot: r.slot);
    }
    if (r is _NewsHeaderRow) {
      return _SectionHeader(
        title: l10n.news,
        actionLabel: l10n.more,
        onAction: widget.onGoToNews,
      );
    }
    if (r is _NewsRow) {
      return _MiniNewsCard(
        item: r.item,
        locale: locale,
        onTap: () => Navigator.push(
          ctx,
          MaterialPageRoute(builder: (_) => NewsDetailScreen(item: r.item)),
        ),
      );
    }
    if (r is _FooterRow) {
      return Padding(
        padding: const EdgeInsets.only(bottom: 24),
        child: _InfoFooter(locale: locale),
      );
    }
    return const SizedBox.shrink();
  }

  void _openCompetition(BuildContext ctx, HomeMatchCompetition comp, String locale) {
    if (comp.dataUrl.isEmpty) return;
    final url = comp.dataUrl;
    // Show an interstitial ad (subject to the frequency cap) before the
    // competition page, mirroring the website and the other open paths.
    AdInterstitialScreen.open(
      ctx,
      dataUrl: url,
      destinationBuilder: (_) => CompetitionDataScreen(
        dataUrl: url,
        title: comp.getTitle(locale),
        seasonName: '',
      ),
    );
  }

}

// ── Feed row model ────────────────────────────────────────────────────────────

sealed class _Row {
  const _Row();
}

class _MsgRow extends _Row {
  final bool loading;
  final bool error;
  final bool news;
  final bool favEmpty; // Favourites tab, no matches in the loaded window
  const _MsgRow(
      {this.loading = false,
      this.error = false,
      this.news = false,
      this.favEmpty = false});
}

// Favourites tab with nothing followed yet.
class _FavEmptyRow extends _Row {
  const _FavEmptyRow();
}

class _LoadRow extends _Row {
  final bool older;
  const _LoadRow({required this.older});
}

class _DateRow extends _Row {
  final String date;
  final bool isToday;
  final int count; // matches that day (in the current All/Favourites view)
  const _DateRow(this.date, this.isToday, this.count);
}

/// "37 مباراة" / "37 matches", with the Arabic number agreement (مباراتان for
/// two, مباريات for three to ten). Same wording as the web's matchCountLabel.
String _matchCountLabel(int n, bool isAr) {
  if (!isAr) return '$n ${n == 1 ? 'match' : 'matches'}';
  if (n == 1) return 'مباراة واحدة';
  if (n == 2) return 'مباراتان';
  if (n >= 3 && n <= 10) return '$n مباريات';
  return '$n مباراة';
}

/// "Updated just now" / "Updated 5 min ago", ticking on its own every 30s so
/// the home list doesn't rebuild for it. Same wording as the website.
class _UpdatedAgo extends StatefulWidget {
  final DateTime at;
  final bool isAr;
  const _UpdatedAgo({required this.at, required this.isAr});

  @override
  State<_UpdatedAgo> createState() => _UpdatedAgoState();
}

class _UpdatedAgoState extends State<_UpdatedAgo> {
  Timer? _tick;

  @override
  void initState() {
    super.initState();
    _tick = Timer.periodic(const Duration(seconds: 30), (_) {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _tick?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final min = DateTime.now().difference(widget.at).inMinutes;
    final label = min < 1
        ? (widget.isAr ? 'تم التحديث الآن' : 'Updated just now')
        : (widget.isAr ? 'تم التحديث منذ $min د' : 'Updated $min min ago');
    return Text('⟳ $label',
        style: TextStyle(color: AppColors.hint, fontSize: 10));
  }
}

/// The light-blue day chip floating over the list's upper corner.
class _FloatingDateChip extends StatelessWidget {
  final String label;
  const _FloatingDateChip({required this.label});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
      decoration: BoxDecoration(
        color: AppColors.cardBg.withValues(alpha: 0.95),
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: AppColors.aqua.withValues(alpha: 0.4)),
        boxShadow: const [
          BoxShadow(color: Colors.black26, blurRadius: 6, offset: Offset(0, 2)),
        ],
      ),
      child: Text(
        label,
        style: TextStyle(
          color: AppColors.aqua,
          fontWeight: FontWeight.bold,
          fontSize: 12,
        ),
      ),
    );
  }
}

class _CompRow extends _Row {
  final HomeMatchCompetition comp;
  const _CompRow(this.comp);
}

class _GroupRow extends _Row {
  final String group;
  final Map<String, String>? stageName; // null unless several stages
  const _GroupRow(this.group, this.stageName);
}

class _MatchRow extends _Row {
  final HomeMatch m;
  const _MatchRow(this.m);
}

// `slot` names the match the unit follows, so each slot logs one impression.
class _AdRow extends _Row {
  final AdItem ad;
  final String slot;
  const _AdRow(this.ad, this.slot);
}

class _RailRow extends _Row {
  final List<AdItem> ads;
  final String slot;
  const _RailRow(this.ads, this.slot);
}

class _NewsHeaderRow extends _Row {
  const _NewsHeaderRow();
}

class _NewsRow extends _Row {
  final NewsItem item;
  const _NewsRow(this.item);
}

class _FooterRow extends _Row {
  const _FooterRow();
}

// ── Section header ────────────────────────────────────────────────────────────

class _SectionHeader extends StatelessWidget {
  final String title;
  final String? actionLabel;
  final VoidCallback? onAction;

  const _SectionHeader({required this.title, this.actionLabel, this.onAction});

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 8),
      child: Row(
        children: [
          Text(
            title,
            style: TextStyle(
              color: AppColors.white,
              fontWeight: FontWeight.bold,
              fontSize: 15,
            ),
          ),
          const Spacer(),
          if (actionLabel != null && onAction != null)
            GestureDetector(
              onTap: onAction,
              child: Text(
                actionLabel!,
                style: TextStyle(color: AppColors.aqua, fontSize: 12),
              ),
            ),
        ],
      ),
    );
  }
}

// ── Loading card ──────────────────────────────────────────────────────────────

class _LoadingCard extends StatelessWidget {
  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      padding: const EdgeInsets.all(24),
      decoration: BoxDecoration(
        color: AppColors.cardBg,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AppColors.border),
      ),
      child: Center(
        child: CircularProgressIndicator(color: AppColors.aqua, strokeWidth: 2),
      ),
    );
  }
}

// ── Empty card ────────────────────────────────────────────────────────────────

class _EmptyCard extends StatelessWidget {
  final String message;

  const _EmptyCard({required this.message});

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      padding: const EdgeInsets.symmetric(vertical: 24, horizontal: 16),
      decoration: BoxDecoration(
        color: AppColors.cardBg,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AppColors.border),
      ),
      child: Text(
        message,
        textAlign: TextAlign.center,
        style: TextStyle(color: AppColors.teal, fontSize: 13),
      ),
    );
  }
}

// ── Favourites empty prompt ─────────────────────────────────────────────────────

class _FavEmptyCard extends StatelessWidget {
  final bool isAr;
  const _FavEmptyCard({required this.isAr});

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 16),
      padding: const EdgeInsets.symmetric(vertical: 32, horizontal: 20),
      decoration: BoxDecoration(
        color: AppColors.cardBg,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        children: [
          const Text('⭐', style: TextStyle(fontSize: 36)),
          const SizedBox(height: 12),
          Text(
            isAr ? 'لا توجد مفضلة بعد' : 'No favourites yet',
            style: TextStyle(
              color: AppColors.white,
              fontWeight: FontWeight.bold,
              fontSize: 14,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            isAr
                ? 'لم تختر أي فريق أو بطولة في المفضلة بعد. اضغط على النجمة ⭐ في صفحة أي فريق أو بطولة لإضافته هنا.'
                : 'No favourite team or competition selected yet. Tap the ⭐ on any team or competition to add it here.',
            textAlign: TextAlign.center,
            style: TextStyle(color: AppColors.hint, fontSize: 12, height: 1.5),
          ),
        ],
      ),
    );
  }
}

// ── Mini news card ────────────────────────────────────────────────────────────

class _MiniNewsCard extends StatelessWidget {
  final NewsItem item;
  final String locale;
  final VoidCallback onTap;

  const _MiniNewsCard({
    required this.item,
    required this.locale,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final thumb = item.allImages.isNotEmpty ? item.allImages.first : null;
    return GestureDetector(
      onTap: onTap,
      child: Container(
        margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(
          color: AppColors.cardBg,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: AppColors.border),
        ),
        child: Row(
          children: [
            ClipRRect(
              borderRadius: BorderRadius.circular(8),
              child: thumb != null
                  ? CachedNetworkImage(
                      imageUrl: cloudinaryUrl(thumb, width: 240),
                      width: 72,
                      height: 56,
                      fit: BoxFit.cover,
                      errorWidget: (context, url, err) => _fallback(),
                    )
                  : _fallback(),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    item.getTitle(locale),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      color: AppColors.aqua,
                      fontWeight: FontWeight.bold,
                      fontSize: 12,
                      height: 1.4,
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    AppDateUtils.formatNewsDate(item.date, locale),
                    style: TextStyle(color: AppColors.hint, fontSize: 10),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _fallback() => Container(
    width: 72,
    height: 56,
    color: AppColors.darkBg,
    child: Icon(Icons.newspaper, color: AppColors.teal, size: 24),
  );
}

// ── Footer with info links ─────────────────────────────────────────────────────

class _InfoFooter extends StatelessWidget {
  final String locale;
  const _InfoFooter({required this.locale});

  void _push(BuildContext ctx, Widget screen) =>
      Navigator.push(ctx, MaterialPageRoute(builder: (_) => screen));

  @override
  Widget build(BuildContext context) {
    final l10n = L10n(locale);
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
      child: Column(
        children: [
          Divider(color: AppColors.border),
          const SizedBox(height: 6),
          Row(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              _link(context, l10n.about,
                  () => _push(context, const AboutScreen())),
              _dot(),
              _link(context, l10n.privacyPolicy,
                  () => _push(context, const PrivacyPolicyScreen())),
              _dot(),
              _link(context, l10n.terms,
                  () => _push(context, const TermsScreen())),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            '© 2025 Youth Scores · youthscores.org',
            style: TextStyle(color: AppColors.border, fontSize: 10),
          ),
        ],
      ),
    );
  }

  Widget _link(BuildContext ctx, String label, VoidCallback onTap) =>
      GestureDetector(
        onTap: onTap,
        child: Text(label,
            style: TextStyle(color: AppColors.hint, fontSize: 11)),
      );

  Widget _dot() => Padding(
        padding: const EdgeInsets.symmetric(horizontal: 8),
        child: Text('·', style: TextStyle(color: AppColors.border)),
      );
}
