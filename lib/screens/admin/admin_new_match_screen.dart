import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import '../../core/constants/app_colors.dart';
import '../../core/models/admin/match_entry.dart';
import '../../core/models/admin/structure_models.dart';
import '../../core/providers/admin_auth.dart';
import '../../core/providers/app_provider.dart';
import '../../core/services/admin_api.dart';
import 'admin_error.dart';
import 'admin_widgets.dart';
import 'venue_autocomplete_field.dart';

/// Create a fixture in a competition. Mirrors the web NewMatchForm: pick the
/// stage (and group, in a group stage), the two teams — narrowed to that
/// group's or stage's teams — date/time, week, venue and status.
class AdminNewMatchScreen extends StatefulWidget {
  final EntryCompetition competition;
  final List<EntryTeam> teams;
  const AdminNewMatchScreen(
      {super.key, required this.competition, required this.teams});

  @override
  State<AdminNewMatchScreen> createState() => _AdminNewMatchScreenState();
}

class _AdminNewMatchScreenState extends State<AdminNewMatchScreen> {
  final _api = AdminApi();
  int? _homeId;
  int? _awayId;
  // The stage (and, in a group stage, the group) the match is filed under.
  // None picked = the server's default stage, as before.
  List<MStage> _stages = const [];
  int? _stageId;
  int? _groupId;
  // The teams the pickers are narrowed to (a group's, else a listed stage's);
  // null = every team. _scopeLoading hides all teams while a set is fetched,
  // so an outside team can't be picked in that window.
  Set<int>? _scope;
  bool _scopeLoading = false;

  @override
  void initState() {
    super.initState();
    _loadStages();
  }

  Future<void> _loadStages() async {
    final token = context.read<AdminAuth>().token;
    if (token == null) return;
    try {
      final s = await _api.stages(token, widget.competition.id);
      if (mounted) setState(() => _stages = s);
    } catch (_) {
      // Without the list the form still works: the server files the match
      // under its default stage.
    }
  }

  MStage? get _stage => _stages.where((s) => s.id == _stageId).firstOrNull;

  // Re-read the team scope after the stage or group changes.
  Future<void> _rescope() async {
    final token = context.read<AdminAuth>().token;
    final stage = _stage;
    final gid = _groupId;
    setState(() {
      _scope = null;
      _homeId = null;
      _awayId = null;
      _scopeLoading = token != null && (gid != null || (stage?.teamCount ?? 0) > 0);
    });
    if (!_scopeLoading) return;
    try {
      final ids = gid != null
          ? (await _api.groupTeams(token!, gid)).map((t) => t.id).toSet()
          : (await _api.stageTeams(token!, stage!.id)).map((t) => t.id).toSet();
      // Ignore a late answer for a stage / group the admin has since left.
      if (!mounted || _stageId != stage?.id || _groupId != gid) return;
      setState(() {
        _scope = ids.isEmpty ? null : ids;
        _scopeLoading = false;
      });
    } catch (_) {
      if (mounted) setState(() => _scopeLoading = false);
    }
  }
  DateTime _date = DateTime.now();
  TimeOfDay _time = const TimeOfDay(hour: 18, minute: 0);
  bool _tbd = false;
  final _week = TextEditingController();
  final _venue = TextEditingController();
  String _status = 'scheduled';
  bool _busy = false;

  @override
  void dispose() {
    _week.dispose();
    _venue.dispose();
    super.dispose();
  }

  String _ymd(DateTime d) =>
      '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
  String get _hm =>
      '${_time.hour.toString().padLeft(2, '0')}:${_time.minute.toString().padLeft(2, '0')}';

  // 12-hour display (the value is still submitted as 24h "HH:mm").
  String get _hm12 {
    final h = _time.hourOfPeriod == 0 ? 12 : _time.hourOfPeriod;
    final m = _time.minute.toString().padLeft(2, '0');
    return '$h:$m ${_time.period == DayPeriod.am ? 'AM' : 'PM'}';
  }

  Future<void> _submit() async {
    final isAr = context.read<AppProvider>().locale == 'ar';
    final token = context.read<AdminAuth>().token;
    if (token == null) return;
    if (_homeId == null || _awayId == null) {
      showAdminError(context, isAr ? 'اختر الفريقين' : 'Pick both teams');
      return;
    }
    if (_homeId == _awayId) {
      showAdminError(
          context, isAr ? 'الفريقان متطابقان' : 'Teams must differ');
      return;
    }
    setState(() => _busy = true);
    try {
      await _api.createMatch(token, widget.competition.id, {
        'home_team_id': _homeId,
        'away_team_id': _awayId,
        'date': _tbd ? '' : _ymd(_date),
        'time': _tbd ? '' : _hm,
        'week': _week.text.trim(),
        'venue': _venue.text.trim(),
        'status': _status,
        if (_stageId != null) 'stage_id': _stageId,
        if (_groupId != null) 'group_id': _groupId,
        // A group match carries the group's name as its round label, like the web.
        if (_groupId != null)
          'round': _stage?.groups.where((g) => g.id == _groupId).firstOrNull?.name(true) ?? '',
      });
      if (!mounted) return;
      Navigator.pop(context, true);
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      showAdminError(context, e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final isAr = context.watch<AppProvider>().locale == 'ar';
    final locale = isAr ? 'ar' : 'en';
    final scope = _scope;
    final teamItems = [
      if (!_scopeLoading)
        for (final t in widget.teams)
          if (scope == null || scope.contains(t.id))
            DropdownMenuItem(value: t.id, child: Text(t.label(locale))),
    ];
    final stage = _stage;
    final groups = stage?.type == 'group' ? stage!.groups : const <MGroup>[];

    return Scaffold(
      appBar: AppBar(title: Text(isAr ? 'مباراة جديدة' : 'New match')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (_stages.isNotEmpty)
            AdminField(
              label: isAr ? 'الدور' : 'Stage',
              child: DropdownButtonFormField<int?>(
                initialValue: _stageId,
                isExpanded: true,
                dropdownColor: AppColors.cardBg,
                decoration: adminInputDecoration(),
                items: [
                  DropdownMenuItem<int?>(
                      value: null, child: Text(isAr ? '— اختر الدور' : '— Pick a stage')),
                  for (final s in _stages)
                    DropdownMenuItem<int?>(
                        value: s.id,
                        child: Text(s.name(isAr).isNotEmpty ? s.name(isAr) : s.type)),
                ],
                onChanged: (v) {
                  _stageId = v;
                  _groupId = null;
                  _rescope();
                },
              ),
            ),
          if (groups.isNotEmpty)
            AdminField(
              label: isAr ? 'المجموعة' : 'Group',
              child: DropdownButtonFormField<int?>(
                // Rebuilt per stage so the old stage's group doesn't linger.
                key: ValueKey('group-$_stageId'),
                initialValue: _groupId,
                isExpanded: true,
                dropdownColor: AppColors.cardBg,
                decoration: adminInputDecoration(),
                items: [
                  DropdownMenuItem<int?>(
                      value: null, child: Text(isAr ? '— اختر المجموعة' : '— Pick a group')),
                  for (final g in groups)
                    DropdownMenuItem<int?>(value: g.id, child: Text(g.name(isAr))),
                ],
                onChanged: (v) {
                  _groupId = v;
                  _rescope();
                },
              ),
            ),
          if (_scopeLoading)
            const Padding(
                padding: EdgeInsets.only(bottom: 8), child: LinearProgressIndicator()),
          AdminField(
            label: isAr ? 'الفريق المضيف' : 'Home team',
            child: DropdownButtonFormField<int>(
              // Rebuilt when the scope changes, so a cleared pick shows as empty.
              key: ValueKey('home-$_stageId-$_groupId'),
              initialValue: _homeId,
              isExpanded: true,
              dropdownColor: AppColors.cardBg,
              decoration: adminInputDecoration(),
              items: teamItems,
              onChanged: (v) => setState(() => _homeId = v),
            ),
          ),
          AdminField(
            label: isAr ? 'الفريق الضيف' : 'Away team',
            child: DropdownButtonFormField<int>(
              key: ValueKey('away-$_stageId-$_groupId'),
              initialValue: _awayId,
              isExpanded: true,
              dropdownColor: AppColors.cardBg,
              decoration: adminInputDecoration(),
              items: teamItems,
              onChanged: (v) => setState(() => _awayId = v),
            ),
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(isAr ? 'موعد غير محدد' : 'Date TBD',
                style: TextStyle(color: AppColors.white, fontSize: 14)),
            value: _tbd,
            activeThumbColor: AppColors.aqua,
            onChanged: (v) => setState(() => _tbd = v),
          ),
          if (!_tbd)
            Row(children: [
              Expanded(
                child: AdminField(
                  label: isAr ? 'التاريخ' : 'Date',
                  child: _PickerTile(
                    text: _ymd(_date),
                    icon: Icons.calendar_today,
                    onTap: () async {
                      final d = await showDatePicker(
                        context: context,
                        initialDate: _date,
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
                  child: _PickerTile(
                    text: _hm12,
                    icon: Icons.access_time,
                    onTap: () async {
                      final t = await showTimePicker(
                          context: context,
                          initialTime: _time,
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
            ),
          ]),
          AdminField(
            label: isAr ? 'الملعب' : 'Venue',
            child: VenueAutocompleteField(
              controller: _venue,
              style: TextStyle(color: AppColors.white),
              decoration: adminInputDecoration(),
            ),
          ),
          const SizedBox(height: 20),
          SizedBox(
            width: double.infinity,
            child: FilledButton(
              onPressed: _busy ? null : _submit,
              style: FilledButton.styleFrom(
                backgroundColor: AppColors.aqua,
                padding: const EdgeInsets.symmetric(vertical: 14),
              ),
              child: _busy
                  ? const SizedBox(
                      width: 20,
                      height: 20,
                      child: CircularProgressIndicator(
                          strokeWidth: 2, color: Colors.white))
                  : Text(isAr ? 'إنشاء المباراة' : 'Create match',
                      style: const TextStyle(fontWeight: FontWeight.bold)),
            ),
          ),
        ],
      ),
    );
  }
}

class _PickerTile extends StatelessWidget {
  final String text;
  final IconData icon;
  final VoidCallback onTap;
  const _PickerTile(
      {required this.text, required this.icon, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return InkWell(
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
          Text(text, style: TextStyle(color: AppColors.white, fontSize: 13.5)),
        ]),
      ),
    );
  }
}
