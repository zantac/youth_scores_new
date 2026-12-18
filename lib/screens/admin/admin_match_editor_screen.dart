import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';
import '../../core/constants/app_colors.dart';
import '../../core/models/admin/match_draft.dart';
import '../../core/models/admin/match_entry.dart';
import '../../core/models/admin/structure_models.dart';
import '../../core/providers/admin_auth.dart';
import '../../core/providers/app_provider.dart';
import '../../core/services/admin_api.dart';
import 'admin_content_tab.dart' show showNewsEditor;
import 'admin_error.dart';
import 'admin_widgets.dart';
import 'venue_autocomplete_field.dart';

/// Edit an existing match: score, status, schedule, venue, note, stage/group,
/// goals, cards, line-up and substitutions. Mirrors the web MatchEditor.
class AdminMatchEditorScreen extends StatefulWidget {
  final EntryMatch initial;
  final List<EntryTeam> teams;
  final List<MStage> stages;
  const AdminMatchEditorScreen(
      {super.key, required this.initial, required this.teams, this.stages = const []});

  @override
  State<AdminMatchEditorScreen> createState() => _AdminMatchEditorScreenState();
}

class _AdminMatchEditorScreenState extends State<AdminMatchEditorScreen> {
  final _api = AdminApi();
  late EntryMatch _m;

  final _home = TextEditingController();
  final _away = TextEditingController();
  final _homePen = TextEditingController();
  final _awayPen = TextEditingController();
  final _week = TextEditingController();
  final _venue = TextEditingController();
  final _note = TextEditingController();
  late String _status;
  DateTime? _date;
  TimeOfDay? _time;
  bool _busy = false;

  // Stage / group assignment.
  int? _stageId;
  int? _groupId;

  // Line-up (edited one side at a time, saved as a whole).
  final _lnExtra = TextEditingController();
  String _lnSide = 'home';
  List<String> _lnStarters = const [];
  List<String> _lnSubs = const [];
  List<String> _lnCalled = const []; // called up, role not yet decided
  // Unsaved picks of the side not on screen, so switching sides keeps them.
  final Map<String, EntrySide> _lnDrafts = {};
  // The squad on screen is exactly what was just saved.
  bool _lineupSaved = false;
  // Registered players per team id (position-ordered), for line-up entry.
  final Map<int, List<RosterPlayer>> _players = {};

  List<MStage> get _stages => widget.stages;

  @override
  void initState() {
    super.initState();
    _m = widget.initial;
    _show(matchFields(_m));
    _stageId = _m.row.stageId;
    _groupId = _m.row.groupId;
    _resetLineup();
    _loadPlayers();
  }

  Future<void> _loadPlayers() async {
    final token = context.read<AdminAuth>().token;
    if (token == null) return;
    for (final id in [_m.row.home.id, _m.row.away.id]) {
      try {
        final ps = await _api.teamPlayers(token, id);
        if (!mounted) return;
        setState(() => _players[id] = ps);
      } catch (_) {}
    }
  }

  MatchFields get _shown => {
        'home_score': _home.text.trim(),
        'away_score': _away.text.trim(),
        'home_penalty_score': _homePen.text.trim(),
        'away_penalty_score': _awayPen.text.trim(),
        'status': _status,
        'week': _week.text.trim(),
        'venue': _venue.text.trim(),
        'note': _note.text.trim(),
        'date': _date == null ? '' : _ymd(_date!),
        'time': _date == null || _time == null ? '' : _hm(_time!),
      };

  void _show(MatchFields f) {
    final texts = {
      _home: 'home_score',
      _away: 'away_score',
      _homePen: 'home_penalty_score',
      _awayPen: 'away_penalty_score',
      _week: 'week',
      _venue: 'venue',
      _note: 'note',
    };
    texts.forEach((c, key) {
      // Only when it differs: assigning moves the cursor.
      if (c.text.trim() != f[key]) c.text = f[key]!;
    });
    _status = f['status']!;
    _date = _parseDate(f['date']!);
    _time = _parseTime(f['time']!);
  }

  // Every save returns the whole match, possibly with another admin's changes.
  // Anything not being edited here follows the server; the rest stays as typed.
  void _adopt(EntryMatch next) {
    final fields = rebaseMatchFields(_shown, matchFields(_m), matchFields(next));
    final placementClean =
        _stageId == _m.row.stageId && _groupId == _m.row.groupId;
    final lineupClean = !_lnDirty || _lineupSaved;
    _lineupSaved = false;
    _m = next;
    _show(fields);
    if (placementClean) {
      _stageId = next.row.stageId;
      _groupId = next.row.groupId;
    }
    if (lineupClean) _resetLineup();
  }

  void _switchLineupSide(String side) {
    if (side == _lnSide) return;
    if (_lnDirty) {
      _lnDrafts[_lnSide] = EntrySide(
          teamId: _lnTeamId,
          starters: _lnStarters,
          subs: _lnSubs,
          called: _lnCalled);
    }
    _lnSide = side;
    final draft = _lnDrafts.remove(side);
    if (draft == null) {
      _resetLineup();
    } else {
      _lnStarters = draft.starters;
      _lnSubs = draft.subs;
      _lnCalled = draft.called;
    }
  }

  void _resetLineup() {
    final side = _lnSide == 'home' ? _m.lineupHome : _m.lineupAway;
    _lnStarters = List<String>.from(side.starters);
    _lnSubs = List<String>.from(side.subs);
    _lnCalled = List<String>.from(side.called);
  }

  @override
  void dispose() {
    for (final c in [_home, _away, _homePen, _awayPen, _week, _venue, _note, _lnExtra]) {
      c.dispose();
    }
    super.dispose();
  }

  DateTime? _parseDate(String s) {
    final p = s.split('-');
    if (p.length != 3) return null;
    final y = int.tryParse(p[0]), m = int.tryParse(p[1]), d = int.tryParse(p[2]);
    if (y == null || m == null || d == null) return null;
    return DateTime(y, m, d);
  }

  TimeOfDay? _parseTime(String s) {
    final p = s.split(':');
    if (p.length < 2) return null;
    final h = int.tryParse(p[0]), m = int.tryParse(p[1]);
    if (h == null || m == null) return null;
    return TimeOfDay(hour: h, minute: m);
  }

  String _ymd(DateTime d) =>
      '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
  String _hm(TimeOfDay t) =>
      '${t.hour.toString().padLeft(2, '0')}:${t.minute.toString().padLeft(2, '0')}';

  // 12-hour display (the value is still stored as 24h "HH:mm").
  String _fmt12(TimeOfDay t) {
    final h = t.hourOfPeriod == 0 ? 12 : t.hourOfPeriod;
    final m = t.minute.toString().padLeft(2, '0');
    return '$h:$m ${t.period == DayPeriod.am ? 'AM' : 'PM'}';
  }

  int _teamIdForSide(String side) =>
      side == 'home' ? _m.row.home.id : _m.row.away.id;

  /// True when the action succeeded; a failure has already been shown.
  Future<bool> _run(Future<EntryMatch> Function() action) async {
    setState(() => _busy = true);
    try {
      final m = await action();
      if (!mounted) return false;
      setState(() => _adopt(m));
      return true;
    } catch (e) {
      if (!mounted) return false;
      if (handleAdminError(context, e)) return false;
      showAdminError(context, e);
      return false;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _saveCore() async {
    final token = context.read<AdminAuth>().token;
    if (token == null) return;
    final body = changedMatchFields(matchFields(_m), _shown);
    if (scoresScheduledMatch(_shown, body)) {
      final finished = await _askFinished();
      if (finished == null || !mounted) return;
      if (finished) {
        body['status'] = 'completed';
        setState(() => _status = 'completed');
      }
    }
    final ok = await _run(() => _api.updateMatch(token, _m.id, body));
    if (ok && mounted) {
      final isAr = context.read<AppProvider>().locale == 'ar';
      ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(isAr ? 'تم الحفظ' : 'Saved')));
    }
  }

  /// True: the match is over. False: keep it scheduled. Null: don't save.
  Future<bool?> _askFinished() {
    final isAr = context.read<AppProvider>().locale == 'ar';
    return showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: AppColors.cardBg,
        content: Text(
            isAr
                ? '⚠️ أدخلت نتيجة والمباراة ما زالت «مجدولة»، فلن تُحتسب في الترتيب ولن تظهر كنتيجة. هل انتهت المباراة؟'
                : "⚠️ The match is still scheduled, so this score won't count in the table or show as a result. Is it over?",
            style: TextStyle(color: AppColors.white, fontSize: 14)),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: Text(isAr ? 'إلغاء' : 'Cancel')),
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: Text(isAr ? 'احفظها مجدولة' : 'Keep scheduled')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              style: FilledButton.styleFrom(backgroundColor: AppColors.aqua),
              child: Text(isAr ? 'نعم، انتهت' : 'Yes, it is over')),
        ],
      ),
    );
  }

  MStage? get _selectedStage {
    for (final s in _stages) {
      if (s.id == _stageId) return s;
    }
    return null;
  }

  Future<void> _saveStage() async {
    final token = context.read<AdminAuth>().token;
    if (token == null) return;
    final groups = _selectedStage?.groups ?? const <MGroup>[];
    MGroup? g;
    for (final x in groups) {
      if (x.id == _groupId) g = x;
    }
    final isAr = context.read<AppProvider>().locale == 'ar';
    final body = <String, dynamic>{
      'stage_id': _stageId,
      'group_id': _groupId,
      if (g != null) 'round': g.name(isAr),
    };
    await _run(() => _api.updateMatch(token, _m.id, body));
  }

  // ── Line-up ───────────────────────────────────────────────────────────────
  int get _lnTeamId => _lnSide == 'home' ? _m.row.home.id : _m.row.away.id;

  // Registered players arrive position-ordered from the server; keep that order,
  // then append any named-but-unregistered player (created on the fly), sorted.
  List<RosterPlayer> get _lnRosterPlayers => _players[_lnTeamId] ?? const [];
  Map<String, String> get _posOf =>
      {for (final p in _lnRosterPlayers) p.name: p.position};

  List<String> get _lnRoster {
    final seen = <String>{};
    final out = <String>[];
    for (final p in _lnRosterPlayers) {
      if (seen.add(p.name)) out.add(p.name);
    }
    final extras = <String>[];
    for (final n in [..._lnStarters, ..._lnSubs, ..._lnCalled]) {
      if (seen.add(n)) extras.add(n);
    }
    extras.sort();
    return [...out, ...extras];
  }

  bool _inSquad(String n) =>
      _lnStarters.contains(n) || _lnSubs.contains(n) || _lnCalled.contains(n);
  int get _lnTotal => _lnStarters.length + _lnSubs.length + _lnCalled.length;

  // Move a player to exactly one role, or out of the squad entirely (null).
  void _place(String name, String? role) {
    setState(() {
      _lnStarters = _lnStarters.where((x) => x != name).toList();
      _lnSubs = _lnSubs.where((x) => x != name).toList();
      _lnCalled = _lnCalled.where((x) => x != name).toList();
      if (role == 'start') _lnStarters = [..._lnStarters, name];
      if (role == 'sub') _lnSubs = [..._lnSubs, name];
      if (role == 'called') _lnCalled = [..._lnCalled, name];
    });
  }

  // استدعاء: in/out of the squad. أساسي/بديل: set that role (auto-calls); tapping
  // the active role again drops back to just "called".
  void _callToggle(String n) => _place(n, _inSquad(n) ? null : 'called');
  void _starterToggle(String n) => _place(n, _lnStarters.contains(n) ? 'called' : 'start');
  void _subToggle(String n) => _place(n, _lnSubs.contains(n) ? 'called' : 'sub');

  Future<void> _saveLineup() async {
    final token = context.read<AdminAuth>().token;
    if (token == null) return;
    // A pick can still be tapped while this is saving; if so, keep it as a draft.
    final sent = _squadKey;
    await _run(() async {
      final m = await _api.setLineup(
          token, _m.id, _lnTeamId, _lnStarters, _lnSubs, _lnCalled);
      _lineupSaved = sent == _squadKey;
      return m;
    });
  }

  String get _squadKey => [_lnStarters, _lnSubs, _lnCalled]
      .map((names) => names.join('|'))
      .join('||');

  // The saved-lineup draft still matches the server (nothing to save first).
  bool get _lnDirty {
    final side = _lnSide == 'home' ? _m.lineupHome : _m.lineupAway;
    return _lnStarters.join('|') != side.starters.join('|') ||
        _lnSubs.join('|') != side.subs.join('|') ||
        _lnCalled.join('|') != side.called.join('|');
  }

  // The whole called squad for a side — the names to suggest when entering
  // substitutions; falls back to the roster before a squad is saved.
  List<String> _squadFor(String side) {
    final ln = side == 'home' ? _m.lineupHome : _m.lineupAway;
    final named = ln.all;
    final tid = side == 'home' ? _m.row.home.id : _m.row.away.id;
    return named.isNotEmpty
        ? named
        : (_players[tid] ?? const <RosterPlayer>[]).map((p) => p.name).toList();
  }

  Map<String, List<String>> get _squads =>
      {'home': _squadFor('home'), 'away': _squadFor('away')};

  // The names to suggest when entering goals/cards: the saved squad first, then
  // the rest of the roster. The squad is often entered only partially, so it
  // orders the list but never hides a registered player.
  List<String> _eventNamesFor(String side) {
    final tid = side == 'home' ? _m.row.home.id : _m.row.away.id;
    return {
      ..._squadFor(side),
      ...(_players[tid] ?? const <RosterPlayer>[]).map((p) => p.name),
    }.toList();
  }

  Map<String, List<String>> get _eventNames =>
      {'home': _eventNamesFor('home'), 'away': _eventNamesFor('away')};

  // Fetch the prefilled squad-news draft, then open the news editor so the admin
  // can add a cover photo, review, and publish it (no auto-post).
  Future<void> _squadNews() async {
    final token = context.read<AdminAuth>().token;
    if (token == null) return;
    final isAr = context.read<AppProvider>().locale == 'ar';
    setState(() => _busy = true);
    Map<String, dynamic> draft;
    try {
      draft = await _api.squadNewsDraft(token, _m.id, _lnTeamId);
    } catch (e) {
      if (!mounted) return;
      setState(() => _busy = false);
      if (handleAdminError(context, e)) return;
      showAdminError(context, e);
      return;
    }
    if (!mounted) return;
    setState(() => _busy = false);
    final saved = await showNewsEditor(
      context,
      api: _api,
      token: token,
      draftTitle: '${draft['title'] ?? ''}',
      draftBody: '${draft['body'] ?? ''}',
      draftDate: '${draft['date'] ?? ''}',
    );
    if (saved == true && mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(isAr ? '✅ تم نشر خبر القائمة' : '✅ Squad news published'),
      ));
    }
  }

  // ── Substitutions ───────────────────────────────────────────────────────────
  Future<void> _editSub(EntrySub? sub) async {
    final token = context.read<AdminAuth>().token;
    if (token == null) return;
    final locale = context.read<AppProvider>().locale;
    final body = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      backgroundColor: AppColors.darkBg,
      builder: (_) => _SubSheet(
        sub: sub,
        homeName: _m.row.home.getName(locale),
        awayName: _m.row.away.getName(locale),
        squads: _squads,
      ),
    );
    if (body == null) return;
    final side = body.remove('side') as String;
    body['team_id'] = _teamIdForSide(side);
    await _run(() => sub == null
        ? _api.addSub(token, _m.id, body)
        : _api.updateSub(token, sub.id, body));
  }

  @override
  Widget build(BuildContext context) {
    final isAr = context.watch<AppProvider>().locale == 'ar';
    final locale = isAr ? 'ar' : 'en';
    // Editor-only actions: a data-entry clerk gets a 403 from the backend.
    final canEdit = context.watch<AdminAuth>().user?.canEdit ?? false;

    return Scaffold(
      appBar: AppBar(
        title: Text(isAr ? 'تعديل المباراة' : 'Edit match'),
        actions: [
          if (_busy)
            const Padding(
              padding: EdgeInsets.only(right: 16),
              child: Center(
                  child: SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(strokeWidth: 2))),
            ),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Text('${_m.row.home.label(locale)}  ×  ${_m.row.away.label(locale)}',
              style: TextStyle(
                  color: AppColors.white,
                  fontSize: 16,
                  fontWeight: FontWeight.bold)),
          const SizedBox(height: 16),
          // ── Score + status ────────────────────────────────────────────────
          Row(children: [
            Expanded(child: _scoreField(_home, isAr ? 'المضيف' : 'Home')),
            const SizedBox(width: 10),
            Expanded(child: _scoreField(_away, isAr ? 'الضيف' : 'Away')),
          ]),
          AdminField(
            label: isAr ? 'الحالة' : 'Status',
            child: DropdownButtonFormField<String>(
              initialValue: _status,
              isExpanded: true,
              dropdownColor: AppColors.cardBg,
              decoration: adminInputDecoration(),
              items: [
                for (final s in MatchStatus.all)
                  DropdownMenuItem(
                      value: s.value, child: Text(isAr ? s.ar : s.en)),
              ],
              onChanged: (v) => setState(() => _status = v ?? 'scheduled'),
            ),
          ),
          Row(children: [
            Expanded(child: _scoreField(_homePen, isAr ? 'ترجيح المضيف' : 'Pen. home')),
            const SizedBox(width: 10),
            Expanded(child: _scoreField(_awayPen, isAr ? 'ترجيح الضيف' : 'Pen. away')),
          ]),
          // ── Schedule ──────────────────────────────────────────────────────
          Row(children: [
            Expanded(
              child: AdminField(
                label: isAr ? 'التاريخ' : 'Date',
                child: _picker(
                  _date == null ? (isAr ? 'غير محدد' : 'TBD') : _ymd(_date!),
                  Icons.calendar_today,
                  () async {
                    final d = await showDatePicker(
                      context: context,
                      initialDate: _date ?? DateTime.now(),
                      firstDate: DateTime(2015),
                      lastDate: DateTime(2100),
                    );
                    if (d != null) setState(() => _date = d);
                  },
                ),
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: AdminField(
                label: isAr ? 'الوقت' : 'Time',
                child: _picker(
                  _time == null ? '—' : _fmt12(_time!),
                  Icons.access_time,
                  () async {
                    final t = await showTimePicker(
                        context: context,
                        initialTime: _time ?? const TimeOfDay(hour: 18, minute: 0),
                        builder: (context, child) => MediaQuery(
                              data: MediaQuery.of(context)
                                  .copyWith(alwaysUse24HourFormat: false),
                              child: child!,
                            ));
                    if (t != null) setState(() => _time = t);
                  },
                ),
              ),
            ),
          ]),
          if (_date != null)
            Align(
              alignment: AlignmentDirectional.centerStart,
              child: TextButton.icon(
                onPressed: () => setState(() {
                  _date = null;
                  _time = null;
                }),
                icon: Icon(Icons.clear, size: 16, color: AppColors.hint),
                label: Text(isAr ? 'مسح التاريخ' : 'Clear date',
                    style: TextStyle(color: AppColors.hint, fontSize: 12)),
              ),
            ),
          Row(children: [
            Expanded(
              child: AdminField(
                label: isAr ? 'الجولة' : 'Week',
                child: TextField(
                  controller: _week,
                  keyboardType: TextInputType.number,
                  style: TextStyle(color: AppColors.white),
                  decoration: adminInputDecoration(),
                ),
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: AdminField(
                label: isAr ? 'الملعب' : 'Venue',
                child: VenueAutocompleteField(
                  controller: _venue,
                  style: TextStyle(color: AppColors.white),
                  decoration: adminInputDecoration(),
                ),
              ),
            ),
          ]),
          AdminField(
            label: isAr ? 'ملاحظة' : 'Note',
            child: TextField(
              controller: _note,
              maxLines: 2,
              style: TextStyle(color: AppColors.white),
              decoration: adminInputDecoration(),
            ),
          ),
          SizedBox(
            width: double.infinity,
            child: FilledButton.icon(
              onPressed: _busy ? null : _saveCore,
              style: FilledButton.styleFrom(
                backgroundColor: AppColors.aqua,
                padding: const EdgeInsets.symmetric(vertical: 14),
              ),
              icon: const Icon(Icons.save),
              label: Text(isAr ? 'حفظ' : 'Save',
                  style: const TextStyle(fontWeight: FontWeight.bold)),
            ),
          ),
          const SizedBox(height: 8),
          const Divider(),
          // ── Goals ─────────────────────────────────────────────────────────
          _sectionHeader(isAr ? 'الأهداف' : 'Goals',
              onAdd: () => _editGoal(null)),
          for (final g in _m.goals)
            _eventTile(
              side: g.side,
              locale: locale,
              main: g.scorer,
              sub: [
                if (g.assist != null && g.assist!.isNotEmpty)
                  (isAr ? 'صناعة ${g.assist}' : 'assist ${g.assist}'),
                if (g.isPenalty) (isAr ? 'ركلة جزاء' : 'pen'),
                if (g.isOwnGoal) (isAr ? 'عكسية' : 'OG'),
              ].join(' · '),
              minute: g.minute,
              onEdit: () => _editGoal(g),
              onDelete: () => _run(() =>
                  _api.deleteGoal(context.read<AdminAuth>().token!, g.id)),
            ),
          const SizedBox(height: 8),
          // ── Missed penalties (in play) ────────────────────────────────────
          // A scored one is a goal ticked «penalty» above; shootout kicks are
          // separate.
          _sectionHeader(isAr ? 'ضربات جزاء ضائعة' : 'Missed penalties',
              onAdd: () => _editMissedPen(null)),
          for (final p in _m.missedPenalties)
            _eventTile(
              side: p.side,
              locale: locale,
              main: p.player,
              sub: p.outcome == 'saved'
                  ? (p.keeper != null
                      ? (isAr ? 'تصدّى لها ${p.keeper}' : 'saved by ${p.keeper}')
                      : (isAr ? 'تصدّى لها الحارس' : 'saved'))
                  : (isAr ? 'خارج المرمى / القائم' : 'off target / post'),
              minute: p.minute,
              onEdit: () => _editMissedPen(p),
              onDelete: () => _run(() =>
                  _api.deleteMissedPen(context.read<AdminAuth>().token!, p.id)),
            ),
          const SizedBox(height: 8),
          // ── Cards ─────────────────────────────────────────────────────────
          _sectionHeader(isAr ? 'البطاقات' : 'Cards',
              onAdd: () => _editCard(null)),
          for (final c in _m.cards)
            _eventTile(
              side: c.side,
              locale: locale,
              main: c.player,
              sub: _cardLabel(c.cardType, isAr),
              minute: c.minute,
              onEdit: () => _editCard(c),
              onDelete: () => _run(() =>
                  _api.deleteCard(context.read<AdminAuth>().token!, c.id)),
            ),
          // ── Stage / group ─────────────────────────────────────────────────
          if (_stages.isNotEmpty) ...[
            const SizedBox(height: 8),
            const Divider(),
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 6),
              child: Text(isAr ? 'الدور والمجموعة' : 'Stage & group',
                  style: TextStyle(
                      color: AppColors.white, fontWeight: FontWeight.bold, fontSize: 15)),
            ),
            AdminField(
              label: isAr ? 'الدور' : 'Stage',
              child: DropdownButtonFormField<int?>(
                initialValue: _stageId,
                isExpanded: true,
                dropdownColor: AppColors.cardBg,
                decoration: adminInputDecoration(),
                items: [
                  DropdownMenuItem(value: null, child: Text(isAr ? '— بدون دور' : '— No stage')),
                  for (final s in _stages)
                    DropdownMenuItem(value: s.id, child: Text(s.name(isAr))),
                ],
                onChanged: (v) => setState(() {
                  _stageId = v;
                  _groupId = null;
                }),
              ),
            ),
            if ((_selectedStage?.groups ?? const []).isNotEmpty)
              AdminField(
                label: isAr ? 'المجموعة' : 'Group',
                child: DropdownButtonFormField<int?>(
                  initialValue: _groupId,
                  isExpanded: true,
                  dropdownColor: AppColors.cardBg,
                  decoration: adminInputDecoration(),
                  items: [
                    DropdownMenuItem(value: null, child: Text(isAr ? '— بدون مجموعة' : '— No group')),
                    for (final g in _selectedStage!.groups)
                      DropdownMenuItem(value: g.id, child: Text(g.name(isAr))),
                  ],
                  onChanged: (v) => setState(() => _groupId = v),
                ),
              ),
            SizedBox(
              width: double.infinity,
              child: FilledButton(
                onPressed: _busy ? null : _saveStage,
                style: FilledButton.styleFrom(backgroundColor: AppColors.aqua),
                child: Text(isAr ? 'حفظ الدور / المجموعة' : 'Save stage / group'),
              ),
            ),
          ],
          // ── Line-up ───────────────────────────────────────────────────────
          const SizedBox(height: 8),
          const Divider(),
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Row(children: [
              Text(isAr ? 'القائمة المستدعاة' : 'Called squad',
                  style: TextStyle(
                      color: AppColors.white, fontWeight: FontWeight.bold, fontSize: 15)),
              const Spacer(),
              Text('$_lnTotal ${isAr ? 'مستدعى' : 'called'} · ${_lnStarters.length} ${isAr ? 'أساسي' : 'start'} · ${_lnSubs.length} ${isAr ? 'بديل' : 'sub'}',
                  style: TextStyle(color: AppColors.hint, fontSize: 11)),
            ]),
          ),
          Text(isAr ? 'استدعِ اللاعبين، ثم حدّد الأساسي/البديل لاحقًا عند معرفتهم.' : 'Call players up, then set starter/sub later.',
              style: TextStyle(color: AppColors.hint, fontSize: 11)),
          const SizedBox(height: 4),
          _SideToggle(
            side: _lnSide,
            homeName: _m.row.home.getName(locale),
            awayName: _m.row.away.getName(locale),
            onChanged: (s) {
              if (!_busy) setState(() => _switchLineupSide(s));
            },
          ),
          for (final n in _lnRoster) _lineupRow(n, isAr),
          if (_lnRoster.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 8),
              child: Text(isAr ? 'لا توجد قائمة لهذا الفريق بعد' : 'No squad for this team yet',
                  style: TextStyle(color: AppColors.hint, fontSize: 12)),
            ),
          Row(children: [
            Expanded(
              child: TextField(
                controller: _lnExtra,
                style: TextStyle(color: AppColors.white),
                decoration: adminInputDecoration(hint: isAr ? 'أضف لاعبًا غير مسجّل…' : 'Add unlisted player…'),
              ),
            ),
            const SizedBox(width: 8),
            IconButton(
              onPressed: () {
                final n = _lnExtra.text.trim();
                if (n.isNotEmpty && !_inSquad(n)) {
                  setState(() => _lnCalled = [..._lnCalled, n]);
                }
                _lnExtra.clear();
              },
              icon: Icon(Icons.add_circle, color: AppColors.aqua),
            ),
          ]),
          const SizedBox(height: 8),
          SizedBox(
            width: double.infinity,
            child: FilledButton(
              onPressed: _busy ? null : _saveLineup,
              style: FilledButton.styleFrom(backgroundColor: AppColors.aqua),
              child: Text(isAr ? 'حفظ التشكيلة' : 'Save line-up'),
            ),
          ),
          // Publish the called squad as a news item (title + names + club logo).
          // Editor-only — the squad-news draft endpoint 403s for a clerk.
          if (canEdit) ...[
            const SizedBox(height: 8),
            SizedBox(
              width: double.infinity,
              child: OutlinedButton.icon(
                onPressed: (_busy || _lnDirty || _lnTotal == 0) ? null : _squadNews,
                icon: const Icon(Icons.campaign, size: 18),
                style: OutlinedButton.styleFrom(
                    foregroundColor: AppColors.orange,
                    side: BorderSide(color: AppColors.orange.withValues(alpha: 0.5))),
                label: Text(isAr ? 'تجهيز خبر القائمة' : 'Prepare squad news'),
              ),
            ),
            if (_lnDirty && _lnTotal > 0)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(isAr ? 'احفظ القائمة أولًا. سيفتح محرّر الأخبار لإضافة الصورة والنشر.' : 'Save first. The news editor opens to add a photo and publish.',
                    style: TextStyle(color: AppColors.hint, fontSize: 11)),
              ),
          ],
          // ── Substitutions ─────────────────────────────────────────────────
          const SizedBox(height: 8),
          const Divider(),
          _sectionHeader(isAr ? 'التبديلات' : 'Substitutions', onAdd: () => _editSub(null)),
          for (final s in _m.subs)
            _eventTile(
              side: s.side,
              locale: locale,
              main: '↑ ${s.playerIn}',
              sub: '↓ ${s.playerOut}',
              minute: s.minute,
              onEdit: () => _editSub(s),
              onDelete: () => _run(() =>
                  _api.deleteSub(context.read<AdminAuth>().token!, s.id)),
            ),
          const SizedBox(height: 40),
        ],
      ),
    );
  }

  String _cardLabel(String type, bool isAr) {
    switch (type) {
      case 'red':
        return isAr ? 'حمراء' : 'Red';
      case 'second_yellow':
        return isAr ? 'صفراء ثانية' : '2nd yellow';
      default:
        return isAr ? 'صفراء' : 'Yellow';
    }
  }

  Widget _scoreField(TextEditingController c, String label) => AdminField(
        label: label,
        child: TextField(
          controller: c,
          keyboardType: TextInputType.number,
          // Scores are non-negative integers; block the '-' sign and non-digits.
          inputFormatters: [FilteringTextInputFormatter.digitsOnly],
          textAlign: TextAlign.center,
          style: TextStyle(
              color: AppColors.white,
              fontSize: 18,
              fontWeight: FontWeight.bold),
          decoration: adminInputDecoration(),
        ),
      );

  Widget _picker(String text, IconData icon, VoidCallback onTap) => InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(12),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 14),
          decoration: BoxDecoration(
            color: AppColors.cardBg,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: AppColors.border),
          ),
          child: Row(children: [
            Icon(icon, color: AppColors.aqua, size: 16),
            const SizedBox(width: 8),
            Expanded(
              child: Text(text,
                  style: TextStyle(color: AppColors.white, fontSize: 13.5)),
            ),
          ]),
        ),
      );

  Widget _sectionHeader(String label, {required VoidCallback onAdd}) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: Row(children: [
          Text(label,
              style: TextStyle(
                  color: AppColors.white,
                  fontWeight: FontWeight.bold,
                  fontSize: 15)),
          const Spacer(),
          TextButton.icon(
            onPressed: _busy ? null : onAdd,
            icon: Icon(Icons.add, size: 18, color: AppColors.aqua),
            label: Text('Add', style: TextStyle(color: AppColors.aqua)),
          ),
        ]),
      );

  Widget _eventTile({
    required String side,
    required String locale,
    required String main,
    required String sub,
    required int? minute,
    required VoidCallback onEdit,
    required VoidCallback onDelete,
  }) {
    final teamName =
        side == 'home' ? _m.row.home.getName(locale) : _m.row.away.getName(locale);
    return Container(
      margin: const EdgeInsets.symmetric(vertical: 3),
      padding: const EdgeInsets.fromLTRB(12, 8, 4, 8),
      decoration: BoxDecoration(
        color: AppColors.cardBg,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.border),
      ),
      child: Row(children: [
        if (minute != null)
          Container(
            margin: const EdgeInsets.only(right: 8),
            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
            decoration: BoxDecoration(
              color: AppColors.darkBg,
              borderRadius: BorderRadius.circular(6),
            ),
            child: Text("$minute'",
                style: TextStyle(color: AppColors.aqua, fontSize: 11)),
          ),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(main.isEmpty ? '—' : main,
                  style: TextStyle(
                      color: AppColors.white,
                      fontSize: 13,
                      fontWeight: FontWeight.w600)),
              Text([teamName, if (sub.isNotEmpty) sub].join(' · '),
                  style: TextStyle(color: AppColors.hint, fontSize: 11)),
            ],
          ),
        ),
        IconButton(
          visualDensity: VisualDensity.compact,
          icon: Icon(Icons.edit, size: 18, color: AppColors.teal),
          onPressed: _busy ? null : onEdit,
        ),
        IconButton(
          visualDensity: VisualDensity.compact,
          icon: const Icon(Icons.delete_outline, size: 18, color: Colors.redAccent),
          onPressed: _busy ? null : onDelete,
        ),
      ]),
    );
  }

  Widget _lineupRow(String n, bool isAr) {
    final isStart = _lnStarters.contains(n);
    final isSub = _lnSubs.contains(n);
    final member = _inSquad(n);
    final pos = _posOf[n] ?? '';
    Widget pill(String label, bool on, Color color, VoidCallback onTap) => InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(8),
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 6),
            decoration: BoxDecoration(
              color: on ? color.withValues(alpha: 0.15) : Colors.transparent,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: on ? color : AppColors.border),
            ),
            child: Text(label,
                style: TextStyle(
                    color: on ? color : AppColors.hint,
                    fontSize: 11,
                    fontWeight: FontWeight.bold)),
          ),
        );
    return Container(
      margin: const EdgeInsets.symmetric(vertical: 3),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: AppColors.cardBg,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.border),
      ),
      child: Row(children: [
        Expanded(
          child: Row(children: [
            Flexible(
              child: Text(n,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                      color: member ? AppColors.white : AppColors.hint,
                      fontSize: 13)),
            ),
            if (pos.isNotEmpty) ...[
              const SizedBox(width: 6),
              Text(pos,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(color: AppColors.hint, fontSize: 10.5)),
            ],
          ]),
        ),
        pill(isAr ? 'استدعاء' : 'Call', member, AppColors.green, () => _callToggle(n)),
        const SizedBox(width: 6),
        pill(isAr ? 'أساسي' : 'Start', isStart, AppColors.aqua, () => _starterToggle(n)),
        const SizedBox(width: 6),
        pill(isAr ? 'بديل' : 'Sub', isSub, AppColors.orange, () => _subToggle(n)),
      ]),
    );
  }

  // ── Goal add/edit ───────────────────────────────────────────────────────
  Future<void> _editGoal(EntryGoal? goal) async {
    final token = context.read<AdminAuth>().token;
    if (token == null) return;
    final body = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      backgroundColor: AppColors.darkBg,
      builder: (_) => _GoalSheet(
        goal: goal,
        homeName: _m.row.home.getName(context.read<AppProvider>().locale),
        awayName: _m.row.away.getName(context.read<AppProvider>().locale),
        squads: _eventNames,
      ),
    );
    if (body == null) return;
    final side = body.remove('side') as String;
    body['team_id'] = _teamIdForSide(side);
    await _run(() => goal == null
        ? _api.addGoal(token, _m.id, body)
        : _api.updateGoal(token, goal.id, body));
  }

  // ── Card add/edit ───────────────────────────────────────────────────────
  Future<void> _editCard(EntryCard? card) async {
    final token = context.read<AdminAuth>().token;
    if (token == null) return;
    final body = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      backgroundColor: AppColors.darkBg,
      builder: (_) => _CardSheet(
        card: card,
        homeName: _m.row.home.getName(context.read<AppProvider>().locale),
        awayName: _m.row.away.getName(context.read<AppProvider>().locale),
        squads: _eventNames,
      ),
    );
    if (body == null) return;
    final side = body.remove('side') as String;
    body['team_id'] = _teamIdForSide(side);
    await _run(() => card == null
        ? _api.addCard(token, _m.id, body)
        : _api.updateCard(token, card.id, body));
  }

  // ── Missed penalty add/edit ─────────────────────────────────────────────
  Future<void> _editMissedPen(EntryMissedPen? pen) async {
    final token = context.read<AdminAuth>().token;
    if (token == null) return;
    final body = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      backgroundColor: AppColors.darkBg,
      builder: (_) => _MissedPenSheet(
        pen: pen,
        homeName: _m.row.home.getName(context.read<AppProvider>().locale),
        awayName: _m.row.away.getName(context.read<AppProvider>().locale),
        squads: _eventNames,
      ),
    );
    if (body == null) return;
    final side = body.remove('side') as String;
    body['team_id'] = _teamIdForSide(side);
    await _run(() => pen == null
        ? _api.addMissedPen(token, _m.id, body)
        : _api.updateMissedPen(token, pen.id, body));
  }
}

// ── Missed-penalty entry sheet ───────────────────────────────────────────────
class _MissedPenSheet extends StatefulWidget {
  final EntryMissedPen? pen;
  final String homeName;
  final String awayName;
  final Map<String, List<String>> squads;
  const _MissedPenSheet(
      {required this.pen, required this.homeName, required this.awayName,
      required this.squads});

  @override
  State<_MissedPenSheet> createState() => _MissedPenSheetState();
}

class _MissedPenSheetState extends State<_MissedPenSheet> {
  late String _side;
  late String _outcome;
  final _player = TextEditingController();
  final _keeper = TextEditingController();
  final _minute = TextEditingController();

  @override
  void initState() {
    super.initState();
    final p = widget.pen;
    _side = p?.side ?? 'home';
    _outcome = p?.outcome ?? 'saved';
    _player.text = p?.player ?? '';
    _keeper.text = p?.keeper ?? '';
    _minute.text = p?.minute?.toString() ?? '';
  }

  @override
  void dispose() {
    _player.dispose();
    _keeper.dispose();
    _minute.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isAr = context.read<AppProvider>().locale == 'ar';
    // The taker is from _side; the keeper who saved it from the other side.
    final other = _side == 'home' ? 'away' : 'home';
    return _SheetScaffold(
      title: isAr ? 'ضربة جزاء ضائعة' : 'Missed penalty',
      onSave: () {
        if (_player.text.trim().isEmpty) return;
        Navigator.pop(context, {
          'side': _side,
          'player': _player.text.trim(),
          'outcome': _outcome,
          'keeper': _outcome == 'saved' ? _keeper.text.trim() : '',
          'minute': _minute.text.trim().isEmpty
              ? null
              : int.tryParse(_minute.text.trim()),
        });
      },
      children: [
        _SideToggle(
            side: _side,
            homeName: widget.homeName,
            awayName: widget.awayName,
            onChanged: (s) => setState(() {
                  _side = s;
                  _keeper.clear();
                })),
        AdminField(
          label: isAr ? 'اللاعب الذي أهدرها' : 'Taker',
          child: _SquadNameField(
              controller: _player,
              autofocus: true,
              squad: widget.squads[_side] ?? const []),
        ),
        Row(children: [
          Expanded(
            child: AdminField(
              label: isAr ? 'كيف ضاعت' : 'How',
              child: DropdownButtonFormField<String>(
                initialValue: _outcome,
                isExpanded: true,
                dropdownColor: AppColors.cardBg,
                decoration: adminInputDecoration(),
                items: [
                  DropdownMenuItem(
                      value: 'saved', child: Text(isAr ? 'تصدّى لها الحارس' : 'Saved')),
                  DropdownMenuItem(
                      value: 'off_target',
                      child: Text(isAr ? 'خارج المرمى / القائم' : 'Off target / post')),
                ],
                onChanged: (v) => setState(() => _outcome = v ?? 'saved'),
              ),
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: AdminField(
              label: isAr ? 'الدقيقة' : 'Minute',
              child: TextField(
                  controller: _minute,
                  keyboardType: TextInputType.number,
                  style: TextStyle(color: AppColors.white),
                  decoration: adminInputDecoration()),
            ),
          ),
        ]),
        if (_outcome == 'saved')
          AdminField(
            label: isAr ? 'الحارس (اختياري)' : 'Keeper (optional)',
            child: _SquadNameField(
                controller: _keeper, squad: widget.squads[other] ?? const []),
          ),
      ],
    );
  }
}

// A player-name field with a type-ahead filter over the called squad: as the
// admin types, matching names drop down (mirroring the web datalist). Free text
// still works (the backend resolves a name to a player, creating one if unknown);
// the list just surfaces the squad so a typo can't quietly invent a player.
class _SquadNameField extends StatefulWidget {
  final TextEditingController controller;
  final List<String> squad;
  final bool autofocus;
  const _SquadNameField(
      {required this.controller, required this.squad, this.autofocus = false});

  @override
  State<_SquadNameField> createState() => _SquadNameFieldState();
}

class _SquadNameFieldState extends State<_SquadNameField> {
  final _focus = FocusNode();

  @override
  void dispose() {
    _focus.dispose();
    super.dispose();
  }

  // Fold Arabic so a match ignores tashkeel, tatweel and alef/ya spelling — the
  // way people actually type when searching.
  String _fold(String s) => s
      .replaceAll(RegExp(r'[ً-ْـ]'), '')
      .replaceAll(RegExp(r'[أإآ]'), 'ا')
      .replaceAll('ى', 'ي')
      .toLowerCase()
      .trim();

  @override
  Widget build(BuildContext context) {
    // No squad saved yet — a plain field (still free text, backend resolves it).
    if (widget.squad.isEmpty) {
      return TextField(
        controller: widget.controller,
        focusNode: _focus,
        autofocus: widget.autofocus,
        style: TextStyle(color: AppColors.white),
        decoration: adminInputDecoration(),
      );
    }
    return LayoutBuilder(builder: (context, constraints) {
      return RawAutocomplete<String>(
        textEditingController: widget.controller,
        focusNode: _focus,
        optionsBuilder: (value) {
          final q = _fold(value.text);
          if (q.isEmpty) return widget.squad; // show the whole squad on focus
          return widget.squad.where((n) => _fold(n).contains(q));
        },
        onSelected: (_) => _focus.unfocus(),
        fieldViewBuilder: (context, controller, focusNode, onSubmit) => TextField(
          controller: controller,
          focusNode: focusNode,
          autofocus: widget.autofocus,
          style: TextStyle(color: AppColors.white),
          decoration: adminInputDecoration().copyWith(
            suffixIcon: Icon(Icons.arrow_drop_down, color: AppColors.hint),
          ),
          onSubmitted: (_) => onSubmit(),
        ),
        optionsViewBuilder: (context, onSelected, options) => Align(
          alignment: Alignment.topRight,
          child: Material(
            color: AppColors.cardBg,
            elevation: 4,
            borderRadius: BorderRadius.circular(10),
            child: SizedBox(
              width: constraints.maxWidth,
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 220),
                child: ListView(
                  padding: EdgeInsets.zero,
                  shrinkWrap: true,
                  children: [
                    for (final o in options)
                      InkWell(
                        onTap: () => onSelected(o),
                        child: Padding(
                          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                          child: Text(o,
                              style: TextStyle(color: AppColors.white, fontSize: 13)),
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ),
        ),
      );
    });
  }
}

// ── Goal entry sheet ─────────────────────────────────────────────────────────
class _GoalSheet extends StatefulWidget {
  final EntryGoal? goal;
  final String homeName;
  final String awayName;
  final Map<String, List<String>> squads;
  const _GoalSheet(
      {required this.goal, required this.homeName, required this.awayName,
      required this.squads});

  @override
  State<_GoalSheet> createState() => _GoalSheetState();
}

class _GoalSheetState extends State<_GoalSheet> {
  late String _side;
  final _scorer = TextEditingController();
  final _assist = TextEditingController();
  final _minute = TextEditingController();
  bool _pen = false;
  bool _og = false;

  @override
  void initState() {
    super.initState();
    final g = widget.goal;
    _side = g?.side ?? 'home';
    _scorer.text = g?.scorer ?? '';
    _assist.text = g?.assist ?? '';
    _minute.text = g?.minute?.toString() ?? '';
    _pen = g?.isPenalty ?? false;
    _og = g?.isOwnGoal ?? false;
  }

  @override
  void dispose() {
    _scorer.dispose();
    _assist.dispose();
    _minute.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isAr = context.read<AppProvider>().locale == 'ar';
    return _SheetScaffold(
      title: isAr ? 'هدف' : 'Goal',
      onSave: () {
        if (_scorer.text.trim().isEmpty) return;
        Navigator.pop(context, {
          'side': _side,
          'scorer': _scorer.text.trim(),
          'assist': _assist.text.trim().isEmpty ? null : _assist.text.trim(),
          'minute': _minute.text.trim().isEmpty
              ? null
              : int.tryParse(_minute.text.trim()),
          'is_penalty': _pen,
          'is_own_goal': _og,
        });
      },
      children: [
        _SideToggle(
            side: _side,
            homeName: widget.homeName,
            awayName: widget.awayName,
            onChanged: (s) => setState(() => _side = s)),
        AdminField(
          label: isAr ? 'الهدّاف' : 'Scorer',
          // An own goal is credited to _side but put in by the opposite team, so
          // the scorer's names come from that other side's squad.
          child: _SquadNameField(
              controller: _scorer,
              autofocus: true,
              squad: widget.squads[_og ? (_side == 'home' ? 'away' : 'home') : _side] ?? const []),
        ),
        Row(children: [
          Expanded(
            child: AdminField(
              label: isAr ? 'صناعة' : 'Assist',
              child: _SquadNameField(
                  controller: _assist, squad: widget.squads[_side] ?? const []),
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: AdminField(
              label: isAr ? 'الدقيقة' : 'Minute',
              child: TextField(
                  controller: _minute,
                  keyboardType: TextInputType.number,
                  style: TextStyle(color: AppColors.white),
                  decoration: adminInputDecoration()),
            ),
          ),
        ]),
        Row(children: [
          Expanded(
            child: CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              controlAffinity: ListTileControlAffinity.leading,
              activeColor: AppColors.aqua,
              title: Text(isAr ? 'ركلة جزاء' : 'Penalty',
                  style: TextStyle(color: AppColors.white, fontSize: 13)),
              value: _pen,
              onChanged: (v) => setState(() => _pen = v ?? false),
            ),
          ),
          Expanded(
            child: CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              controlAffinity: ListTileControlAffinity.leading,
              activeColor: AppColors.aqua,
              title: Text(isAr ? 'عكسية' : 'Own goal',
                  style: TextStyle(color: AppColors.white, fontSize: 13)),
              value: _og,
              onChanged: (v) => setState(() => _og = v ?? false),
            ),
          ),
        ]),
      ],
    );
  }
}

// ── Card entry sheet ─────────────────────────────────────────────────────────
class _CardSheet extends StatefulWidget {
  final EntryCard? card;
  final String homeName;
  final String awayName;
  final Map<String, List<String>> squads;
  const _CardSheet(
      {required this.card, required this.homeName, required this.awayName,
      required this.squads});

  @override
  State<_CardSheet> createState() => _CardSheetState();
}

class _CardSheetState extends State<_CardSheet> {
  late String _side;
  late String _type;
  final _player = TextEditingController();
  final _minute = TextEditingController();

  @override
  void initState() {
    super.initState();
    final c = widget.card;
    _side = c?.side ?? 'home';
    _type = c?.cardType ?? 'yellow';
    _player.text = c?.player ?? '';
    _minute.text = c?.minute?.toString() ?? '';
  }

  @override
  void dispose() {
    _player.dispose();
    _minute.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isAr = context.read<AppProvider>().locale == 'ar';
    return _SheetScaffold(
      title: isAr ? 'بطاقة' : 'Card',
      onSave: () {
        if (_player.text.trim().isEmpty) return;
        Navigator.pop(context, {
          'side': _side,
          'player': _player.text.trim(),
          'card_type': _type,
          'minute': _minute.text.trim().isEmpty
              ? null
              : int.tryParse(_minute.text.trim()),
        });
      },
      children: [
        _SideToggle(
            side: _side,
            homeName: widget.homeName,
            awayName: widget.awayName,
            onChanged: (s) => setState(() => _side = s)),
        AdminField(
          label: isAr ? 'اللاعب' : 'Player',
          child: _SquadNameField(
              controller: _player,
              autofocus: true,
              squad: widget.squads[_side] ?? const []),
        ),
        Row(children: [
          Expanded(
            child: AdminField(
              label: isAr ? 'النوع' : 'Type',
              child: DropdownButtonFormField<String>(
                initialValue: _type,
                isExpanded: true,
                dropdownColor: AppColors.cardBg,
                decoration: adminInputDecoration(),
                items: [
                  DropdownMenuItem(value: 'yellow', child: Text(isAr ? 'صفراء' : 'Yellow')),
                  DropdownMenuItem(
                      value: 'second_yellow', child: Text(isAr ? 'صفراء ثانية' : '2nd yellow')),
                  DropdownMenuItem(value: 'red', child: Text(isAr ? 'حمراء' : 'Red')),
                ],
                onChanged: (v) => setState(() => _type = v ?? 'yellow'),
              ),
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: AdminField(
              label: isAr ? 'الدقيقة' : 'Minute',
              child: TextField(
                  controller: _minute,
                  keyboardType: TextInputType.number,
                  style: TextStyle(color: AppColors.white),
                  decoration: adminInputDecoration()),
            ),
          ),
        ]),
      ],
    );
  }
}

// ── Substitution entry sheet ─────────────────────────────────────────────────
class _SubSheet extends StatefulWidget {
  final EntrySub? sub;
  final String homeName;
  final String awayName;
  final Map<String, List<String>> squads;
  const _SubSheet(
      {required this.sub, required this.homeName, required this.awayName,
      required this.squads});

  @override
  State<_SubSheet> createState() => _SubSheetState();
}

class _SubSheetState extends State<_SubSheet> {
  late String _side;
  final _out = TextEditingController();
  final _in = TextEditingController();
  final _minute = TextEditingController();

  @override
  void initState() {
    super.initState();
    final s = widget.sub;
    _side = s?.side ?? 'home';
    _out.text = s?.playerOut ?? '';
    _in.text = s?.playerIn ?? '';
    _minute.text = s?.minute?.toString() ?? '';
  }

  @override
  void dispose() {
    _out.dispose();
    _in.dispose();
    _minute.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isAr = context.read<AppProvider>().locale == 'ar';
    return _SheetScaffold(
      title: isAr ? 'تبديل' : 'Substitution',
      onSave: () {
        if (_out.text.trim().isEmpty || _in.text.trim().isEmpty) return;
        Navigator.pop(context, {
          'side': _side,
          'player_out': _out.text.trim(),
          'player_in': _in.text.trim(),
          'minute': _minute.text.trim().isEmpty ? null : int.tryParse(_minute.text.trim()),
        });
      },
      children: [
        _SideToggle(
            side: _side,
            homeName: widget.homeName,
            awayName: widget.awayName,
            onChanged: (s) => setState(() => _side = s)),
        AdminField(
          label: isAr ? 'خارج ↓' : 'Out ↓',
          child: _SquadNameField(
              controller: _out, squad: widget.squads[_side] ?? const []),
        ),
        AdminField(
          label: isAr ? 'داخل ↑' : 'In ↑',
          child: _SquadNameField(
              controller: _in, squad: widget.squads[_side] ?? const []),
        ),
        AdminField(
          label: isAr ? 'الدقيقة' : 'Minute',
          child: TextField(
              controller: _minute,
              keyboardType: TextInputType.number,
              style: TextStyle(color: AppColors.white),
              decoration: adminInputDecoration()),
        ),
      ],
    );
  }
}

// ── Shared sheet chrome ──────────────────────────────────────────────────────
class _SheetScaffold extends StatelessWidget {
  final String title;
  final VoidCallback onSave;
  final List<Widget> children;
  const _SheetScaffold(
      {required this.title, required this.onSave, required this.children});

  @override
  Widget build(BuildContext context) {
    final isAr = context.read<AppProvider>().locale == 'ar';
    return Padding(
      padding: EdgeInsets.only(
          left: 16,
          right: 16,
          top: 16,
          bottom: MediaQuery.of(context).viewInsets.bottom + 16),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(children: [
            Text(title,
                style: TextStyle(
                    color: AppColors.white,
                    fontWeight: FontWeight.bold,
                    fontSize: 16)),
            const Spacer(),
            IconButton(
                onPressed: () => Navigator.pop(context),
                icon: Icon(Icons.close, color: AppColors.hint)),
          ]),
          ...children,
          const SizedBox(height: 8),
          FilledButton(
            onPressed: onSave,
            style: FilledButton.styleFrom(
              backgroundColor: AppColors.aqua,
              padding: const EdgeInsets.symmetric(vertical: 14),
            ),
            child: Text(isAr ? 'حفظ' : 'Save',
                style: const TextStyle(fontWeight: FontWeight.bold)),
          ),
        ],
      ),
    );
  }
}

class _SideToggle extends StatelessWidget {
  final String side;
  final String homeName;
  final String awayName;
  final ValueChanged<String> onChanged;
  const _SideToggle(
      {required this.side,
      required this.homeName,
      required this.awayName,
      required this.onChanged});

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 14),
      child: Row(children: [
        Expanded(child: _btn('home', homeName)),
        const SizedBox(width: 8),
        Expanded(child: _btn('away', awayName)),
      ]),
    );
  }

  Widget _btn(String s, String label) {
    final active = side == s;
    return InkWell(
      onTap: () => onChanged(s),
      borderRadius: BorderRadius.circular(10),
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 8),
        decoration: BoxDecoration(
          color: active ? AppColors.aqua.withValues(alpha: 0.15) : AppColors.cardBg,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(
              color: active ? AppColors.aqua : AppColors.border),
        ),
        child: Text(label,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            textAlign: TextAlign.center,
            style: TextStyle(
                color: active ? AppColors.aqua : AppColors.hint,
                fontWeight: FontWeight.bold,
                fontSize: 12.5)),
      ),
    );
  }
}
