import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import '../../core/constants/app_colors.dart';
import '../../core/models/admin/structure_models.dart';
import '../../core/providers/admin_auth.dart';
import '../../core/providers/app_provider.dart';
import '../../core/services/admin_api.dart';
import 'admin_error.dart';
import 'admin_structure_tab.dart' show sDec, sLabel, sheetGrip, showSheet, sectionError;

TextStyle _ts() => TextStyle(color: AppColors.white, fontSize: 13);

Future<bool> _confirm(BuildContext context, String title, String message) async {
  final isAr = context.read<AppProvider>().locale == 'ar';
  final ok = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      backgroundColor: AppColors.dialogBg,
      title: Text(title, style: TextStyle(color: AppColors.white, fontSize: 16)),
      content: Text(message, style: TextStyle(color: AppColors.teal, fontSize: 13)),
      actions: [
        TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: Text(isAr ? 'إلغاء' : 'Cancel')),
        FilledButton(
            style: FilledButton.styleFrom(backgroundColor: AppColors.red),
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(isAr ? 'حذف' : 'Delete')),
      ],
    ),
  );
  return ok == true;
}

/// Stages + groups manager for one competition — the in-app twin of the
/// website's /admin/competition. Reached from the Competitions sub-tab.
class AdminCompetitionStagesScreen extends StatefulWidget {
  final MComp comp;
  const AdminCompetitionStagesScreen({super.key, required this.comp});

  @override
  State<AdminCompetitionStagesScreen> createState() =>
      _AdminCompetitionStagesScreenState();
}

class _AdminCompetitionStagesScreenState
    extends State<AdminCompetitionStagesScreen> {
  final _api = AdminApi();
  bool _loading = true;
  String? _error;
  List<MStage> _stages = const [];
  List<MTeam> _teams = const [];
  String get _token => context.read<AdminAuth>().token ?? '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final results = await Future.wait([
        _api.stages(_token, widget.comp.id),
        _api.compTeamsManage(_token, widget.comp.id),
      ]);
      if (!mounted) return;
      setState(() {
        _stages = results[0] as List<MStage>;
        _teams = results[1] as List<MTeam>;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      setState(() {
        _error = e.toString().replaceFirst('Exception: ', '');
        _loading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final isAr = context.watch<AppProvider>().locale == 'ar';
    final c = widget.comp;
    return Scaffold(
      appBar: AppBar(title: Text(isAr ? 'مراحل البطولة' : 'Competition stages')),
      floatingActionButton: FloatingActionButton.extended(
        backgroundColor: AppColors.aqua,
        onPressed: () async {
          final ok = await showSheet<bool>(
              context, _StageEditor(api: _api, token: _token, cid: c.id));
          if (ok == true) _load();
        },
        icon: const Icon(Icons.add),
        label: Text(isAr ? 'مرحلة' : 'Stage'),
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? sectionError(_error!, _load)
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(
                    padding: const EdgeInsets.fromLTRB(12, 12, 12, 90),
                    children: [
                      // Header
                      Container(
                        padding: const EdgeInsets.all(14),
                        decoration: BoxDecoration(
                          color: AppColors.cardBg,
                          borderRadius: BorderRadius.circular(14),
                          border: Border.all(color: AppColors.border),
                        ),
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Text(c.name(isAr),
                              style: TextStyle(
                                  color: AppColors.white,
                                  fontWeight: FontWeight.bold,
                                  fontSize: 15)),
                          const SizedBox(height: 2),
                          Text(
                            [
                              c.season,
                              if (c.age != null) c.age!,
                              c.sector(isAr),
                              '${_teams.length} ${isAr ? 'فريق' : 'teams'}',
                            ].where((s) => s.isNotEmpty).join(' · '),
                            style: TextStyle(color: AppColors.hint, fontSize: 12),
                          ),
                        ]),
                      ),
                      const SizedBox(height: 12),
                      Text(isAr ? '🗂️ المراحل' : '🗂️ Stages',
                          style: TextStyle(
                              color: AppColors.aqua,
                              fontWeight: FontWeight.bold,
                              fontSize: 14)),
                      const SizedBox(height: 8),
                      if (_stages.isEmpty)
                        Padding(
                          padding: const EdgeInsets.symmetric(vertical: 20),
                          child: Center(
                              child: Text(
                                  isAr
                                      ? 'لا توجد مراحل — أضف المرحلة الأولى'
                                      : 'No stages — add the first one',
                                  style: TextStyle(color: AppColors.hint))),
                        )
                      else
                        for (final s in _stages)
                          _StageCard(
                            api: _api,
                            token: _token,
                            stage: s,
                            teams: _teams,
                            onChanged: _load,
                          ),
                    ],
                  ),
                ),
    );
  }
}

class _StageCard extends StatelessWidget {
  final AdminApi api;
  final String token;
  final MStage stage;
  final List<MTeam> teams;
  final VoidCallback onChanged;
  const _StageCard({
    required this.api,
    required this.token,
    required this.stage,
    required this.teams,
    required this.onChanged,
  });

  @override
  Widget build(BuildContext context) {
    final isAr = context.watch<AppProvider>().locale == 'ar';
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.cardBg,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(children: [
        Row(children: [
          Container(
            width: 28,
            height: 28,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: AppColors.darkBg,
              borderRadius: BorderRadius.circular(8),
            ),
            child: Text('${stage.stageOrder}',
                style: TextStyle(
                    color: AppColors.aqua, fontWeight: FontWeight.bold, fontSize: 12)),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(stage.name(isAr),
                  style: TextStyle(
                      color: AppColors.white, fontWeight: FontWeight.bold, fontSize: 13.5)),
              Text(
                [
                  stageTypeLabel(stage.type, isAr),
                  '${stage.matchCount} ${isAr ? 'مباراة' : 'matches'}',
                  if (stage.type != 'knockout')
                    (stage.carriesPoints
                        ? (isAr ? 'بترحيل النقاط' : 'carries points')
                        : (isAr ? 'يبدأ من الصفر' : 'starts fresh')),
                ].join(' · '),
                style: TextStyle(color: AppColors.hint, fontSize: 11),
              ),
            ]),
          ),
          IconButton(
            visualDensity: VisualDensity.compact,
            onPressed: () async {
              final ok = await showSheet<bool>(
                  context,
                  _StageEditor(
                      api: api, token: token, cid: stage.competitionId, stage: stage));
              if (ok == true) onChanged();
            },
            icon: Icon(Icons.edit, color: AppColors.aqua, size: 18),
          ),
          IconButton(
            visualDensity: VisualDensity.compact,
            onPressed: () async {
              if (!await _confirm(
                  context,
                  isAr ? 'حذف المرحلة' : 'Delete stage',
                  isAr ? 'حذف مرحلة «${stage.name(true)}»؟' : 'Delete "${stage.name(false)}"?')) {
                return;
              }
              try {
                await api.deleteStage(token, stage.id);
                onChanged();
              } catch (e) {
                if (context.mounted && !handleAdminError(context, e)) {
                  showAdminError(context, e);
                }
              }
            },
            icon: Icon(Icons.delete_outline, color: AppColors.red, size: 18),
          ),
        ]),
        // A league or knockout stage without groups can name its teams (the
        // top six, the last eight). None named = every team of the competition.
        if (stage.type != 'group' && stage.groups.isEmpty) ...[
          const Divider(height: 18),
          _StageTeamsBlock(
              api: api, token: token, stage: stage, teams: teams, onChanged: onChanged),
        ],
        if (stage.type != 'knockout') ...[
          const Divider(height: 18),
          _GroupsBlock(
            api: api,
            token: token,
            stage: stage,
            teams: teams,
            onChanged: onChanged,
          ),
        ],
      ]),
    );
  }
}

class _StageTeamsBlock extends StatefulWidget {
  final AdminApi api;
  final String token;
  final MStage stage;
  final List<MTeam> teams;
  final VoidCallback onChanged;
  const _StageTeamsBlock({
    required this.api,
    required this.token,
    required this.stage,
    required this.teams,
    required this.onChanged,
  });

  @override
  State<_StageTeamsBlock> createState() => _StageTeamsBlockState();
}

class _StageTeamsBlockState extends State<_StageTeamsBlock> {
  bool _open = false;

  @override
  Widget build(BuildContext context) {
    final isAr = context.watch<AppProvider>().locale == 'ar';
    final n = widget.stage.teamCount;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      InkWell(
        onTap: () => setState(() => _open = !_open),
        child: Row(children: [
          Icon(_open ? Icons.expand_more : Icons.chevron_left, size: 18, color: AppColors.aqua),
          const SizedBox(width: 4),
          Text(isAr ? 'فرق المرحلة' : 'Stage teams',
              style: TextStyle(
                  color: AppColors.teal, fontSize: 11.5, fontWeight: FontWeight.bold)),
          const SizedBox(width: 6),
          Text(
              n > 0
                  ? (isAr ? '($n فريق)' : '($n teams)')
                  : (isAr ? '(كل فرق البطولة)' : '(every team)'),
              style: TextStyle(color: AppColors.hint, fontSize: 10.5)),
        ]),
      ),
      if (_open)
        _GroupTeams.stage(
            widget.api, widget.token, widget.stage, widget.teams, widget.onChanged),
    ]);
  }
}

class _GroupsBlock extends StatefulWidget {
  final AdminApi api;
  final String token;
  final MStage stage;
  final List<MTeam> teams;
  final VoidCallback onChanged;
  const _GroupsBlock({
    required this.api,
    required this.token,
    required this.stage,
    required this.teams,
    required this.onChanged,
  });

  @override
  State<_GroupsBlock> createState() => _GroupsBlockState();
}

class _GroupsBlockState extends State<_GroupsBlock> {
  bool _adding = false;
  final _name = TextEditingController();
  int? _openGroup;
  // Inline rename: the id of the group being renamed, and its edit buffer.
  int? _editGroupId;
  final _editName = TextEditingController();

  @override
  void dispose() {
    _name.dispose();
    _editName.dispose();
    super.dispose();
  }

  String get _token => widget.token;

  Future<void> _addGroup() async {
    if (_name.text.trim().isEmpty) return;
    try {
      await widget.api.createGroup(_token, widget.stage.id, {'name_ar': _name.text.trim()});
      _name.clear();
      setState(() => _adding = false);
      widget.onChanged();
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      showAdminError(context, e);
    }
  }

  Future<void> _renameGroup(int gid) async {
    final name = _editName.text.trim();
    if (name.isEmpty) return;
    try {
      await widget.api.updateGroup(_token, gid, {'name_ar': name});
      setState(() => _editGroupId = null);
      widget.onChanged();
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      showAdminError(context, e);
    }
  }

  Future<void> _moveGroup(int gid, String direction) async {
    try {
      await widget.api.moveGroup(_token, gid, direction);
      widget.onChanged();
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      showAdminError(context, e);
    }
  }

  @override
  Widget build(BuildContext context) {
    final isAr = context.watch<AppProvider>().locale == 'ar';
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(children: [
        Text(isAr ? 'المجموعات' : 'Groups',
            style: TextStyle(
                color: AppColors.teal, fontSize: 11.5, fontWeight: FontWeight.bold)),
        const Spacer(),
        // Groups or a team list, not both: they'd disagree on who plays.
        if (!_adding && widget.stage.teamCount == 0)
          TextButton(
            onPressed: () => setState(() => _adding = true),
            style: TextButton.styleFrom(visualDensity: VisualDensity.compact),
            child: Text(isAr ? '+ مجموعة' : '+ Group', style: const TextStyle(fontSize: 12)),
          ),
      ]),
      if (_adding)
        Row(children: [
          Expanded(
            child: TextField(
              controller: _name,
              style: _ts(),
              decoration: sDec(isAr ? 'اسم المجموعة (مثال: 2A)' : 'Group name (e.g. 2A)'),
            ),
          ),
          const SizedBox(width: 8),
          FilledButton(
            onPressed: _addGroup,
            style: FilledButton.styleFrom(backgroundColor: AppColors.aqua),
            child: Text(isAr ? 'حفظ' : 'Save'),
          ),
          TextButton(
            onPressed: () {
              _name.clear();
              setState(() => _adding = false);
            },
            child: Text(isAr ? 'إلغاء' : 'Cancel'),
          ),
        ]),
      if (widget.stage.groups.isEmpty && !_adding)
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 4),
          child: Text(
              isAr ? 'بدون مجموعات — جدول واحد لكل الفرق' : 'No groups — one table for all teams',
              style: TextStyle(color: AppColors.hint, fontSize: 11)),
        ),
      for (final g in widget.stage.groups)
        Container(
          margin: const EdgeInsets.only(top: 6),
          padding: const EdgeInsets.all(8),
          decoration: BoxDecoration(
            color: AppColors.darkBg.withValues(alpha: 0.5),
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: AppColors.border),
          ),
          child: Column(children: [
            if (_editGroupId == g.id)
              Row(children: [
                Expanded(
                  child: TextField(
                    controller: _editName,
                    autofocus: true,
                    style: _ts(),
                    decoration: sDec(isAr ? 'اسم المجموعة' : 'Group name'),
                    onSubmitted: (_) => _renameGroup(g.id),
                  ),
                ),
                const SizedBox(width: 8),
                FilledButton(
                  onPressed: () => _renameGroup(g.id),
                  style: FilledButton.styleFrom(backgroundColor: AppColors.aqua),
                  child: Text(isAr ? 'حفظ' : 'Save'),
                ),
                TextButton(
                  onPressed: () => setState(() => _editGroupId = null),
                  child: Text(isAr ? 'إلغاء' : 'Cancel'),
                ),
              ])
            else
            Row(children: [
              Expanded(
                child: InkWell(
                  onTap: () =>
                      setState(() => _openGroup = _openGroup == g.id ? null : g.id),
                  child: Row(children: [
                    Icon(_openGroup == g.id ? Icons.expand_more : Icons.chevron_right,
                        color: AppColors.aqua, size: 18),
                    const SizedBox(width: 4),
                    Text(g.name(isAr),
                        style: TextStyle(
                            color: AppColors.white, fontSize: 12.5, fontWeight: FontWeight.bold)),
                    const SizedBox(width: 6),
                    Text('(${g.teamCount})',
                        style: TextStyle(color: AppColors.hint, fontSize: 11)),
                  ]),
                ),
              ),
              // Reorder — the standings + public group lists follow this order.
              IconButton(
                visualDensity: VisualDensity.compact,
                padding: EdgeInsets.zero,
                constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
                tooltip: isAr ? 'أعلى' : 'Up',
                onPressed: widget.stage.groups.indexOf(g) == 0
                    ? null
                    : () => _moveGroup(g.id, 'up'),
                icon: Icon(Icons.keyboard_arrow_up, size: 20,
                    color: widget.stage.groups.indexOf(g) == 0 ? AppColors.hint : AppColors.aqua),
              ),
              IconButton(
                visualDensity: VisualDensity.compact,
                padding: EdgeInsets.zero,
                constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
                tooltip: isAr ? 'أسفل' : 'Down',
                onPressed: widget.stage.groups.indexOf(g) >= widget.stage.groups.length - 1
                    ? null
                    : () => _moveGroup(g.id, 'down'),
                icon: Icon(Icons.keyboard_arrow_down, size: 20,
                    color: widget.stage.groups.indexOf(g) >= widget.stage.groups.length - 1
                        ? AppColors.hint : AppColors.aqua),
              ),
              InkWell(
                onTap: () => setState(() {
                  _editGroupId = g.id;
                  _editName.text = g.nameAr ?? g.nameEn ?? '';
                }),
                child: Text(isAr ? 'تعديل' : 'Edit',
                    style: TextStyle(color: AppColors.aqua, fontSize: 11, fontWeight: FontWeight.bold)),
              ),
              const SizedBox(width: 10),
              InkWell(
                onTap: () async {
                  if (!await _confirm(
                      context,
                      isAr ? 'حذف المجموعة' : 'Delete group',
                      isAr
                          ? 'حذف مجموعة «${g.name(true)}» و${g.teamCount} فريق منها؟'
                          : 'Delete group "${g.name(false)}" and its ${g.teamCount} teams?')) {
                    return;
                  }
                  try {
                    await widget.api.deleteGroup(_token, g.id);
                    widget.onChanged();
                  } catch (e) {
                    if (context.mounted && !handleAdminError(context, e)) {
                      showAdminError(context, e);
                    }
                  }
                },
                child: Text(isAr ? 'حذف' : 'Delete',
                    style: TextStyle(color: AppColors.red, fontSize: 11, fontWeight: FontWeight.bold)),
              ),
            ]),
            if (_openGroup == g.id)
              _GroupTeams.group(widget.api, _token, g, widget.teams, widget.onChanged),
          ]),
        ),
    ]);
  }
}

/// A team in a group's or a stage's list; [groupTeamId] only for a group.
class _ListedTeam {
  final int id;
  final String label;
  final int? groupTeamId;
  const _ListedTeam(this.id, this.label, [this.groupTeamId]);
}

/// Pick teams from the competition into a list — a group, or a league /
/// knockout stage — with a search and tick-to-add.
class _GroupTeams extends StatefulWidget {
  final List<MTeam> compTeams;
  final VoidCallback onChanged;
  final Future<List<_ListedTeam>> Function() load;
  final Future<void> Function(List<int> ids) add;
  final Future<void> Function(_ListedTeam t) remove;
  final String emptyAr;
  final String emptyEn;
  const _GroupTeams({
    required this.compTeams,
    required this.onChanged,
    required this.load,
    required this.add,
    required this.remove,
    required this.emptyAr,
    required this.emptyEn,
  });

  /// The teams of a group.
  factory _GroupTeams.group(AdminApi api, String token, MGroup group,
          List<MTeam> compTeams, VoidCallback onChanged) =>
      _GroupTeams(
        compTeams: compTeams,
        onChanged: onChanged,
        load: () async => (await api.groupTeams(token, group.id))
            .map((t) => _ListedTeam(t.id, t.label(), t.groupTeamId))
            .toList(),
        add: (ids) => api.addGroupTeams(token, group.id, ids),
        remove: (t) => api.removeGroupTeam(token, t.groupTeamId!),
        emptyAr: 'لا توجد فرق في المجموعة',
        emptyEn: 'No teams in this group',
      );

  /// The teams of a league / knockout stage without groups (none = all).
  factory _GroupTeams.stage(AdminApi api, String token, MStage stage,
          List<MTeam> compTeams, VoidCallback onChanged) =>
      _GroupTeams(
        compTeams: compTeams,
        onChanged: onChanged,
        load: () async => (await api.stageTeams(token, stage.id))
            .map((t) => _ListedTeam(
                t.id, t.nameAr?.isNotEmpty == true ? t.nameAr! : t.clubName))
            .toList(),
        add: (ids) => api.addStageTeams(token, stage.id, ids),
        remove: (t) => api.removeStageTeam(token, stage.id, t.id),
        emptyAr: 'لم تُحدَّد فرق — تشارك كل فرق البطولة',
        emptyEn: 'No teams chosen — every team takes part',
      );

  @override
  State<_GroupTeams> createState() => _GroupTeamsState();
}

class _GroupTeamsState extends State<_GroupTeams> {
  bool _loading = true;
  bool _adding = false;
  List<_ListedTeam> _items = const [];
  final Set<int> _selected = {};
  // A competition can hold 100+ teams; the search narrows the list. Ticks are
  // kept across searches, so several can be found one by one and added at once.
  final _search = TextEditingController();
  String _query = '';

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  // Fold for a forgiving search: Arabic letter variants admins type either way
  // (أ/إ/آ → ا, ى → ي, ة → ه), diacritics and tatweel dropped, Latin lowercased.
  static String _fold(String s) => s
      .toLowerCase()
      .replaceAll(RegExp('[\u064B-\u0652\u0640]'), '')
      .replaceAll(RegExp('[أإآ]'), 'ا')
      .replaceAll('ى', 'ي')
      .replaceAll('ة', 'ه')
      .replaceAll(RegExp(r'\s+'), ' ')
      .trim();

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _loading = true);
    try {
      final v = await widget.load();
      if (!mounted) return;
      setState(() {
        _items = v;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() => _loading = false);
      if (handleAdminError(context, e)) return;
      showAdminError(context, e);
    }
  }

  Future<void> _addSelected() async {
    if (_selected.isEmpty) return;
    setState(() => _adding = true);
    try {
      await widget.add(_selected.toList());
      if (!mounted) return;
      _selected.clear();
      _search.clear();
      _query = '';
      await _load();
      widget.onChanged();
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      showAdminError(context, e);
    } finally {
      if (mounted) setState(() => _adding = false);
    }
  }

  Future<void> _remove(_ListedTeam t) async {
    try {
      await widget.remove(t);
      if (!mounted) return;
      await _load();
      widget.onChanged();
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      showAdminError(context, e);
    }
  }

  @override
  Widget build(BuildContext context) {
    final isAr = context.watch<AppProvider>().locale == 'ar';
    final taken = _items.map((e) => e.id).toSet();
    final available = widget.compTeams.where((t) => !taken.contains(t.id)).toList();
    final needle = _fold(_query);
    final shown = needle.isEmpty
        ? available
        : available
            .where((t) => [t.clubName, t.nameAr, t.nameEn]
                .any((n) => n != null && _fold(n).contains(needle)))
            .toList();
    // «Select all» acts on the teams the search shows, leaving other ticks alone.
    final allSelected =
        shown.isNotEmpty && shown.every((t) => _selected.contains(t.id));
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Column(children: [
        if (available.isNotEmpty)
          Container(
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AppColors.border),
            ),
            child: Column(children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(6, 6, 6, 2),
                child: TextField(
                  controller: _search,
                  onChanged: (v) => setState(() => _query = v),
                  style: TextStyle(color: AppColors.white, fontSize: 12.5),
                  decoration: sDec(isAr ? 'ابحث عن فريق...' : 'Search teams...').copyWith(
                    prefixIcon: Icon(Icons.search, size: 18, color: AppColors.hint),
                    prefixIconConstraints: const BoxConstraints(minWidth: 34),
                  ),
                ),
              ),
              // Select-all row (the shown teams).
              InkWell(
                onTap: shown.isEmpty ? null : () => setState(() {
                  if (allSelected) {
                    _selected.removeAll(shown.map((t) => t.id));
                  } else {
                    _selected.addAll(shown.map((t) => t.id));
                  }
                }),
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
                  child: Row(children: [
                    Icon(allSelected ? Icons.check_box : Icons.check_box_outline_blank,
                        size: 18, color: AppColors.aqua),
                    const SizedBox(width: 8),
                    Text(
                        needle.isNotEmpty
                            ? (isAr ? 'تحديد النتائج (${shown.length})' : 'Select results (${shown.length})')
                            : (isAr ? 'تحديد الكل (${available.length})' : 'Select all (${available.length})'),
                        style: TextStyle(color: AppColors.hint, fontSize: 11, fontWeight: FontWeight.bold)),
                  ]),
                ),
              ),
              const Divider(height: 1),
              ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 220),
                child: ListView(
                  shrinkWrap: true,
                  padding: EdgeInsets.zero,
                  children: [
                    if (shown.isEmpty)
                      Padding(
                        padding: const EdgeInsets.all(10),
                        child: Text(isAr ? 'لا توجد نتائج' : 'No results',
                            textAlign: TextAlign.center,
                            style: TextStyle(color: AppColors.hint, fontSize: 11)),
                      ),
                    for (final t in shown)
                      InkWell(
                        onTap: () => setState(() => _selected.contains(t.id)
                            ? _selected.remove(t.id)
                            : _selected.add(t.id)),
                        child: Padding(
                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
                          child: Row(children: [
                            Icon(
                                _selected.contains(t.id)
                                    ? Icons.check_box
                                    : Icons.check_box_outline_blank,
                                size: 18,
                                color: _selected.contains(t.id) ? AppColors.aqua : AppColors.hint),
                            const SizedBox(width: 8),
                            Expanded(
                              child: Text(
                                  t.nameAr?.isNotEmpty == true ? t.nameAr! : t.clubName,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(color: AppColors.white, fontSize: 12.5)),
                            ),
                          ]),
                        ),
                      ),
                  ],
                ),
              ),
              const Divider(height: 1),
              SizedBox(
                width: double.infinity,
                child: FilledButton(
                  onPressed: (_adding || _selected.isEmpty) ? null : _addSelected,
                  style: FilledButton.styleFrom(
                      backgroundColor: AppColors.aqua, visualDensity: VisualDensity.compact),
                  child: Text(_adding
                      ? '…'
                      : (isAr ? '+ إضافة المحدد (${_selected.length})' : '+ Add selected (${_selected.length})')),
                ),
              ),
            ]),
          ),
        if (_loading)
          const Padding(padding: EdgeInsets.all(8), child: LinearProgressIndicator())
        else if (_items.isEmpty)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Text(isAr ? widget.emptyAr : widget.emptyEn,
                style: TextStyle(color: AppColors.hint, fontSize: 11)),
          )
        else
          for (final t in _items)
            Container(
              margin: const EdgeInsets.only(top: 4),
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
              decoration: BoxDecoration(
                color: AppColors.cardBg,
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: AppColors.border),
              ),
              child: Row(children: [
                Expanded(
                  child: Text(t.label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(color: AppColors.white, fontSize: 12)),
                ),
                InkWell(
                  onTap: () => _remove(t),
                  child: Text(isAr ? 'إزالة' : 'Remove',
                      style: TextStyle(color: AppColors.red, fontSize: 11, fontWeight: FontWeight.bold)),
                ),
              ]),
            ),
      ]),
    );
  }
}

class _StageEditor extends StatefulWidget {
  final AdminApi api;
  final String token;
  final int cid;
  final MStage? stage;
  const _StageEditor({
    required this.api,
    required this.token,
    required this.cid,
    this.stage,
  });

  @override
  State<_StageEditor> createState() => _StageEditorState();
}

class _StageEditorState extends State<_StageEditor> {
  late final TextEditingController _nameAr;
  late final TextEditingController _nameEn;
  late String _type;
  late bool _carries;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    final s = widget.stage;
    _nameAr = TextEditingController(text: s?.nameAr ?? '');
    _nameEn = TextEditingController(text: s?.nameEn ?? '');
    _type = s?.type ?? 'league';
    _carries = s?.carriesPoints ?? true;
  }

  @override
  void dispose() {
    _nameAr.dispose();
    _nameEn.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final isAr = context.read<AppProvider>().locale == 'ar';
    if (_nameAr.text.trim().isEmpty) {
      showAdminError(context, isAr ? 'الاسم بالعربية مطلوب' : 'Arabic name required');
      return;
    }
    setState(() => _busy = true);
    final body = {
      'name_ar': _nameAr.text.trim(),
      'name_en': _nameEn.text.trim(),
      'type': _type,
      'carries_points': _carries,
    };
    try {
      if (widget.stage == null) {
        await widget.api.createStage(widget.token, widget.cid, body);
      } else {
        await widget.api.updateStage(widget.token, widget.stage!.id, body);
      }
      if (!mounted) return;
      Navigator.pop(context, true);
    } catch (e) {
      if (!mounted) return;
      setState(() => _busy = false);
      if (handleAdminError(context, e)) return;
      showAdminError(context, e);
    }
  }

  @override
  Widget build(BuildContext context) {
    final isAr = context.watch<AppProvider>().locale == 'ar';
    return Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
      sheetGrip(),
      Text(
          widget.stage == null
              ? (isAr ? 'مرحلة جديدة' : 'New stage')
              : (isAr ? 'تعديل المرحلة' : 'Edit stage'),
          style: TextStyle(color: AppColors.white, fontWeight: FontWeight.bold, fontSize: 16)),
      const SizedBox(height: 14),
      sLabel(isAr ? 'الاسم (عربي) *' : 'Name (Arabic) *'),
      TextField(controller: _nameAr, style: _ts(), decoration: sDec(isAr ? 'الدوري' : 'League')),
      const SizedBox(height: 10),
      sLabel(isAr ? 'الاسم (إنجليزي)' : 'Name (English)'),
      TextField(controller: _nameEn, style: _ts(), decoration: sDec()),
      const SizedBox(height: 10),
      sLabel(isAr ? 'النوع *' : 'Type *'),
      DropdownButtonFormField<String>(
        initialValue: _type,
        isExpanded: true,
        dropdownColor: AppColors.cardBg,
        style: TextStyle(color: AppColors.white, fontSize: 13),
        decoration: sDec(),
        items: [
          for (final t in stageTypes)
            DropdownMenuItem(value: t, child: Text(stageTypeLabel(t, isAr))),
        ],
        onChanged: (v) => setState(() => _type = v ?? 'league'),
      ),
      if (_type != 'knockout') ...[
        const SizedBox(height: 6),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          activeThumbColor: AppColors.aqua,
          value: _carries,
          onChanged: (v) => setState(() => _carries = v),
          title: Text(isAr ? 'ترحيل النقاط والأهداف' : 'Carry points & goals over',
              style: TextStyle(color: AppColors.white, fontSize: 14)),
          subtitle: Text(
              isAr
                  ? 'مُفعّل = الفرق تكمل بنقاطها · غير مُفعّل = تبدأ من الصفر'
                  : 'On = teams keep points · Off = table starts fresh',
              style: TextStyle(color: AppColors.hint, fontSize: 11)),
        ),
      ],
      const SizedBox(height: 14),
      SizedBox(
        width: double.infinity,
        child: FilledButton(
          onPressed: _busy ? null : _save,
          style: FilledButton.styleFrom(
              backgroundColor: AppColors.aqua,
              padding: const EdgeInsets.symmetric(vertical: 14)),
          child: _busy
              ? const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
              : Text(isAr ? 'حفظ' : 'Save', style: const TextStyle(fontWeight: FontWeight.bold)),
        ),
      ),
      const SizedBox(height: 8),
    ]);
  }
}
