import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import '../../core/constants/app_colors.dart';
import '../../core/models/admin/admin_data.dart';
import '../../core/models/admin/venue_cleanup.dart';
import '../../core/providers/admin_auth.dart';
import '../../core/services/admin_api.dart';
import '../../core/utils/arabic_fold.dart';
import 'admin_error.dart';

/// Venue cleanup — mirrors the web Content → "توحيد الملاعب" tab. The venue on a
/// match was typed as free text for years, so one ground shows under many
/// spellings. The server suggests groups of likely-same spellings; the admin
/// ticks the ones that really are the same ground and links them to a directory
/// venue (or creates one). Linking only sets the match's venue_id — the typed
/// text stays — so any link can be undone.
class AdminVenueCleanupSection extends StatefulWidget {
  const AdminVenueCleanupSection({super.key});

  @override
  State<AdminVenueCleanupSection> createState() => _AdminVenueCleanupSectionState();
}

enum _Filter { pending, done, all }

const _page = 25;

String _vname(AdminVenue? v) => v == null ? '' : (v.nameAr ?? v.nameEn ?? '#${v.id}');

class _AdminVenueCleanupSectionState extends State<AdminVenueCleanupSection> {
  final _api = AdminApi();
  final _search = TextEditingController();
  VenueCleanupData? _data;
  String? _error;
  _Filter _filter = _Filter.pending;
  String _q = '';
  int _shown = _page;

  String get _token => context.read<AdminAuth>().token ?? '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() => _error = null);
    try {
      final d = await _api.venueCleanup(_token);
      if (!mounted) return;
      setState(() => _data = d);
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      setState(() => _error = e.toString().replaceFirst('Exception: ', ''));
    }
  }

  /// Apply a link/unlink locally so the list doesn't jump while the admin works
  /// through it (a full reload regroups and takes a couple of seconds).
  void _applyLocal(List<String> texts, AdminVenue? venue) {
    final d = _data;
    if (d == null) return;
    final set = texts.toSet();
    var delta = 0;
    final groups = <VenueGroup>[];
    for (final g in d.groups) {
      if (!g.spellings.any((s) => set.contains(s.text))) {
        groups.add(g);
        continue;
      }
      final spellings = <VenueSpelling>[];
      for (final s in g.spellings) {
        if (set.contains(s.text)) {
          delta += (venue != null ? s.count : 0) - s.linkedCount;
          spellings.add(s.withLink(venue?.id));
        } else {
          spellings.add(s);
        }
      }
      groups.add(g.withSpellings(spellings));
    }
    final venues = venue != null && !d.venues.any((v) => v.id == venue.id)
        ? [...d.venues, venue]
        : d.venues;
    setState(() => _data = d.copyWith(groups: groups, venues: venues, linked: d.linked + delta));
  }

  @override
  Widget build(BuildContext context) {
    final d = _data;
    if (_error != null) {
      return Center(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Text(_error!, style: const TextStyle(color: AppColors.red), textAlign: TextAlign.center),
          TextButton(onPressed: _load, child: const Text('إعادة المحاولة')),
        ]),
      );
    }
    if (d == null) {
      return Center(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          const CircularProgressIndicator(),
          const SizedBox(height: 10),
          Text('جارٍ تحليل أسماء الملاعب…', style: TextStyle(color: AppColors.hint, fontSize: 12)),
        ]),
      );
    }

    final venues = [...d.venues]..sort((a, b) => _vname(a).compareTo(_vname(b)));
    final byId = {for (final v in venues) v.id: v};
    final groupById = {for (final g in d.groups) g.id: g};
    final nq = foldArabic(_q);
    final list = d.groups.where((g) {
      if (_filter == _Filter.pending && g.done) return false;
      if (_filter == _Filter.done && g.linked == 0) return false;
      return nq.isEmpty || g.spellings.any((s) => foldArabic(s.text).contains(nq));
    }).toList();
    final pct = d.matches == 0 ? 0 : (d.linked * 100 / d.matches).round();

    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(12),
        children: [
          _card(Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('🧹 توحيد أسماء الملاعب',
                  style: TextStyle(color: AppColors.white, fontWeight: FontWeight.bold)),
              const SizedBox(height: 6),
              Text(
                'الأسماء المتشابهة مجمّعة كاقتراح. حدّد الأسماء التي تخص نفس الملعب فعلًا واربطها بملعب مسجّل. '
                'الربط لا يغيّر النص المكتوب في المباراة، ويمكن فكّه في أي وقت.',
                style: TextStyle(color: AppColors.hint, fontSize: 11, height: 1.5),
              ),
              const SizedBox(height: 10),
              ClipRRect(
                borderRadius: BorderRadius.circular(4),
                child: LinearProgressIndicator(
                  value: d.matches == 0 ? 0 : d.linked / d.matches,
                  minHeight: 7,
                  backgroundColor: AppColors.border,
                  color: AppColors.aqua,
                ),
              ),
              const SizedBox(height: 6),
              Text('${d.linked} / ${d.matches} مباراة مربوطة ($pct%) · ${d.spellingCount} اسم مكتوب · ${d.groupCount} مجموعة',
                  style: TextStyle(color: AppColors.teal, fontSize: 11, fontWeight: FontWeight.bold)),
            ],
          )),
          const SizedBox(height: 10),
          Row(children: [
            for (final (f, label) in [
              (_Filter.pending, 'تحتاج ربط'),
              (_Filter.done, 'مربوطة'),
              (_Filter.all, 'الكل'),
            ])
              Expanded(
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 3),
                  child: ChoiceChip(
                    label: SizedBox(width: double.infinity, child: Text(label, textAlign: TextAlign.center)),
                    selected: _filter == f,
                    onSelected: (_) => setState(() {
                      _filter = f;
                      _shown = _page;
                    }),
                    selectedColor: AppColors.aqua,
                    labelStyle: TextStyle(
                        color: _filter == f ? AppColors.darkBg : AppColors.teal,
                        fontSize: 12,
                        fontWeight: FontWeight.bold),
                    showCheckmark: false,
                  ),
                ),
              ),
          ]),
          const SizedBox(height: 8),
          TextField(
            controller: _search,
            onChanged: (v) => setState(() {
              _q = v;
              _shown = _page;
            }),
            style: TextStyle(color: AppColors.white, fontSize: 13),
            decoration: _dec('🔍 ابحث باسم الملعب…'),
          ),
          const SizedBox(height: 8),
          Text('${list.length} مجموعة', style: TextStyle(color: AppColors.hint, fontSize: 11)),
          const SizedBox(height: 6),
          for (final g in list.take(_shown))
            _GroupCard(
              key: ValueKey('${g.id}:${g.main}'),
              group: g,
              venues: venues,
              byId: byId,
              maybe: [for (final i in g.maybe) if (groupById[i] != null) groupById[i]!],
              onSearch: (t) => setState(() {
                _search.text = t;
                _q = t;
                _shown = _page;
              }),
              onApplied: _applyLocal,
            ),
          if (list.length > _shown)
            OutlinedButton(
              onPressed: () => setState(() => _shown += _page),
              child: Text('عرض المزيد (${list.length - _shown})'),
            ),
          if (list.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 24),
              child: Center(
                  child: Text('لا توجد مجموعات هنا 🎉', style: TextStyle(color: AppColors.hint))),
            ),
          const SizedBox(height: 12),
          _MergeVenues(venues: venues, onMerged: _load),
          const SizedBox(height: 24),
        ],
      ),
    );
  }
}

Widget _card(Widget child, {Color? color, Color? border}) => Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: color ?? AppColors.cardBg,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: border ?? AppColors.border),
      ),
      child: child,
    );

InputDecoration _dec(String hint) => InputDecoration(
      isDense: true,
      hintText: hint,
      hintStyle: TextStyle(color: AppColors.hint, fontSize: 13),
      filled: true,
      fillColor: AppColors.darkBg,
      contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 12),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(10),
        borderSide: BorderSide(color: AppColors.border),
      ),
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(10),
        borderSide: BorderSide(color: AppColors.aqua),
      ),
    );

// ── one suggested group ──────────────────────────────────────────────────────

class _GroupCard extends StatefulWidget {
  final VenueGroup group;
  final List<AdminVenue> venues;
  final Map<int, AdminVenue> byId;
  final List<VenueGroup> maybe;
  final ValueChanged<String> onSearch;
  final void Function(List<String> texts, AdminVenue? venue) onApplied;
  const _GroupCard({
    super.key,
    required this.group,
    required this.venues,
    required this.byId,
    required this.maybe,
    required this.onSearch,
    required this.onApplied,
  });

  @override
  State<_GroupCard> createState() => _GroupCardState();
}

class _GroupCardState extends State<_GroupCard> {
  final _api = AdminApi();
  late Set<String> _picked;
  int? _target; // null = new venue
  late final TextEditingController _newName;
  final _newUrl = TextEditingController();
  bool _busy = false;
  (bool, String)? _msg;

  String get _token => context.read<AdminAuth>().token ?? '';

  @override
  void initState() {
    super.initState();
    final g = widget.group;
    _picked = {for (final s in g.spellings) if (!s.isLinked) s.text};
    _target = g.suggestedVenueId;
    _newName = TextEditingController(text: g.main);
  }

  @override
  void dispose() {
    _newName.dispose();
    _newUrl.dispose();
    super.dispose();
  }

  Future<void> _link() async {
    final g = widget.group;
    final texts = [for (final s in g.spellings) if (_picked.contains(s.text)) s.text];
    if (texts.isEmpty) return;
    setState(() {
      _busy = true;
      _msg = null;
    });
    try {
      final (n, venue) = await _api.linkVenueTexts(_token, texts,
          venueId: _target,
          newVenue: _target == null ? {'name_ar': _newName.text.trim(), 'url': _newUrl.text.trim()} : null);
      if (!mounted) return;
      widget.onApplied(texts, venue);
      setState(() {
        _target = venue.id;
        _picked = {};
        _msg = (true, '✅ تم ربط $n مباراة بـ «${_vname(venue)}»');
      });
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      setState(() => _msg = (false, e.toString().replaceFirst('Exception: ', '')));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _unlink(List<String> texts) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        content: Text('فك ربط ${texts.length} اسم؟ يبقى النص المكتوب في المباريات كما هو.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('إلغاء')),
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('فك الربط')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    setState(() {
      _busy = true;
      _msg = null;
    });
    try {
      final n = await _api.unlinkVenueTexts(_token, texts);
      if (!mounted) return;
      widget.onApplied(texts, null);
      setState(() => _msg = (true, 'تم فك ربط $n مباراة'));
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      setState(() => _msg = (false, e.toString().replaceFirst('Exception: ', '')));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final g = widget.group;
    final chosen = [for (final s in g.spellings) if (_picked.contains(s.text)) s];
    final chosenCount = chosen.fold(0, (n, s) => n + s.count);
    final chosenLinked = [for (final s in chosen) if (s.isLinked) s.text];
    final canLink = chosen.isNotEmpty && (_target != null || _newName.text.trim().isNotEmpty);

    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: _card(
        color: g.done ? AppColors.green.withValues(alpha: 0.06) : null,
        border: g.done ? AppColors.green.withValues(alpha: 0.35) : null,
        Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(children: [
              Expanded(
                child: Text(g.main,
                    style: TextStyle(color: AppColors.white, fontWeight: FontWeight.bold, fontSize: 14)),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                decoration: BoxDecoration(
                  color: (g.done ? AppColors.green : AppColors.aqua).withValues(alpha: 0.15),
                  borderRadius: BorderRadius.circular(20),
                ),
                child: Text(g.done ? '✓ مربوطة' : '${g.linked}/${g.total} مباراة',
                    style: TextStyle(
                        color: g.done ? AppColors.green : AppColors.aqua,
                        fontSize: 10,
                        fontWeight: FontWeight.bold)),
              ),
            ]),
            const SizedBox(height: 6),
            for (final s in g.spellings)
              InkWell(
                onTap: () => setState(() =>
                    _picked.contains(s.text) ? _picked.remove(s.text) : _picked.add(s.text)),
                child: Row(children: [
                  Checkbox(
                    value: _picked.contains(s.text),
                    visualDensity: VisualDensity.compact,
                    materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
                    onChanged: (_) => setState(() =>
                        _picked.contains(s.text) ? _picked.remove(s.text) : _picked.add(s.text)),
                  ),
                  Expanded(
                    child: Text(s.text,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(color: AppColors.white, fontSize: 12)),
                  ),
                  for (final l in s.linked)
                    Flexible(
                      child: Text(' 🔗 ${_vname(widget.byId[l.venueId])}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(color: AppColors.green, fontSize: 10)),
                    ),
                  const SizedBox(width: 6),
                  Text('${s.count}', style: TextStyle(color: AppColors.hint, fontSize: 12)),
                ]),
              ),
            if (widget.maybe.isNotEmpty) ...[
              const SizedBox(height: 4),
              Wrap(
                spacing: 6,
                runSpacing: 2,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  Text('قد يكون نفس الملعب:', style: TextStyle(color: AppColors.hint, fontSize: 11)),
                  for (final m in widget.maybe.take(4))
                    InkWell(
                      onTap: () => widget.onSearch(m.main),
                      child: Text(m.main,
                          style: TextStyle(
                              color: AppColors.aqua, fontSize: 11, decoration: TextDecoration.underline)),
                    ),
                ],
              ),
            ],
            const SizedBox(height: 8),
            VenuePickerField(
              venues: widget.venues,
              value: _target,
              allowNew: true,
              suggestedId: g.suggestedVenueId,
              hint: 'اختر الملعب المسجّل…',
              onChanged: (id) => setState(() => _target = id),
            ),
            if (_target == null) ...[
              const SizedBox(height: 6),
              TextField(
                controller: _newName,
                onChanged: (_) => setState(() {}),
                style: TextStyle(color: AppColors.white, fontSize: 13),
                decoration: _dec('اسم الملعب الصحيح'),
              ),
              const SizedBox(height: 6),
              TextField(
                controller: _newUrl,
                textDirection: TextDirection.ltr,
                style: TextStyle(color: AppColors.white, fontSize: 13),
                decoration: _dec('رابط الخريطة (اختياري)'),
              ),
            ],
            if (_msg != null) ...[
              const SizedBox(height: 6),
              Text(_msg!.$2,
                  style: TextStyle(color: _msg!.$1 ? AppColors.green : AppColors.red, fontSize: 11)),
            ],
            const SizedBox(height: 8),
            Row(children: [
              Expanded(
                child: FilledButton(
                  style: FilledButton.styleFrom(
                      backgroundColor: AppColors.aqua, foregroundColor: AppColors.darkBg),
                  onPressed: _busy || !canLink ? null : _link,
                  child: Text(_busy
                      ? 'جارٍ الحفظ…'
                      : chosen.isNotEmpty
                          ? 'ربط $chosenCount مباراة'
                          : 'حدّد الأسماء أولًا'),
                ),
              ),
              if (chosenLinked.isNotEmpty) ...[
                const SizedBox(width: 8),
                OutlinedButton(
                  style: OutlinedButton.styleFrom(foregroundColor: AppColors.red),
                  onPressed: _busy ? null : () => _unlink(chosenLinked),
                  child: const Text('فك الربط'),
                ),
              ],
            ]),
          ],
        ),
      ),
    );
  }
}

// ── type-to-filter venue picker ──────────────────────────────────────────────

/// A field showing the picked directory venue; tapping it opens a sheet whose
/// list narrows with every letter typed (spelling-folded). [allowNew] adds a
/// "➕ ملعب جديد" choice, reported as a null pick.
class VenuePickerField extends StatelessWidget {
  final List<AdminVenue> venues;
  final int? value;
  final bool allowNew;
  final int? suggestedId;
  final String hint;
  final ValueChanged<int?> onChanged;
  const VenuePickerField({
    super.key,
    required this.venues,
    required this.value,
    required this.hint,
    required this.onChanged,
    this.allowNew = false,
    this.suggestedId,
  });

  @override
  Widget build(BuildContext context) {
    final picked = venues.where((v) => v.id == value).firstOrNull;
    final label = picked != null
        ? '${picked.id == suggestedId ? '⭐ ' : ''}${_vname(picked)}${picked.url != null ? ' 📍' : ''}'
        : (allowNew && value == null ? '➕ ملعب جديد…' : hint);
    return InkWell(
      borderRadius: BorderRadius.circular(10),
      onTap: () async {
        final r = await showModalBottomSheet<(bool, int?)>(
          context: context,
          isScrollControlled: true,
          backgroundColor: AppColors.dialogBg,
          builder: (_) => _VenueSearchSheet(venues: venues, allowNew: allowNew, suggestedId: suggestedId),
        );
        if (r != null && r.$1) onChanged(r.$2);
      },
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 12),
        decoration: BoxDecoration(
          color: AppColors.darkBg,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: picked != null ? AppColors.aqua.withValues(alpha: 0.6) : AppColors.border),
        ),
        child: Row(children: [
          Expanded(
            child: Text(label,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                    color: picked != null || allowNew ? AppColors.white : AppColors.hint,
                    fontSize: 13,
                    fontWeight: picked != null ? FontWeight.bold : FontWeight.normal)),
          ),
          Icon(Icons.search, color: AppColors.hint, size: 18),
        ]),
      ),
    );
  }
}

class _VenueSearchSheet extends StatefulWidget {
  final List<AdminVenue> venues;
  final bool allowNew;
  final int? suggestedId;
  const _VenueSearchSheet({required this.venues, required this.allowNew, this.suggestedId});

  @override
  State<_VenueSearchSheet> createState() => _VenueSearchSheetState();
}

class _VenueSearchSheetState extends State<_VenueSearchSheet> {
  String _q = '';

  @override
  Widget build(BuildContext context) {
    final nq = foldArabic(_q);
    final hits = widget.venues
        .where((v) => nq.isEmpty || foldArabic('${v.nameAr ?? ''} ${v.nameEn ?? ''}').contains(nq))
        .toList()
      // The suggested venue first when nothing is typed.
      ..sort((a, b) => (b.id == widget.suggestedId ? 1 : 0) - (a.id == widget.suggestedId ? 1 : 0));
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.of(context).viewInsets.bottom),
      child: SizedBox(
        height: MediaQuery.of(context).size.height * 0.7,
        child: Column(children: [
          Padding(
            padding: const EdgeInsets.all(12),
            child: TextField(
              autofocus: true,
              onChanged: (v) => setState(() => _q = v),
              style: TextStyle(color: AppColors.white, fontSize: 14),
              decoration: _dec('🔍 اكتب اسم الملعب…'),
            ),
          ),
          if (widget.allowNew)
            ListTile(
              dense: true,
              leading: Icon(Icons.add, color: AppColors.aqua),
              title: Text('ملعب جديد', style: TextStyle(color: AppColors.aqua, fontWeight: FontWeight.bold)),
              onTap: () => Navigator.pop(context, (true, null)),
            ),
          Expanded(
            child: hits.isEmpty
                ? Center(child: Text('لا يوجد ملعب بهذا الاسم', style: TextStyle(color: AppColors.hint)))
                : ListView.separated(
                    itemCount: hits.length,
                    separatorBuilder: (_, _) => Divider(height: 1, color: AppColors.border.withValues(alpha: 0.4)),
                    itemBuilder: (_, i) {
                      final v = hits[i];
                      return ListTile(
                        dense: true,
                        title: Text('${v.id == widget.suggestedId ? '⭐ ' : ''}${_vname(v)}',
                            style: TextStyle(color: AppColors.white, fontSize: 13)),
                        trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                          if (v.url != null) const Text('📍 '),
                          Text('#${v.id}', style: TextStyle(color: AppColors.hint, fontSize: 11)),
                        ]),
                        onTap: () => Navigator.pop(context, (true, v.id)),
                      );
                    },
                  ),
          ),
        ]),
      ),
    );
  }
}

// ── merge two directory duplicates ───────────────────────────────────────────

class _MergeVenues extends StatefulWidget {
  final List<AdminVenue> venues;
  final Future<void> Function() onMerged;
  const _MergeVenues({required this.venues, required this.onMerged});

  @override
  State<_MergeVenues> createState() => _MergeVenuesState();
}

class _MergeVenuesState extends State<_MergeVenues> {
  final _api = AdminApi();
  int? _from;
  int? _into;
  bool _busy = false;
  (bool, String)? _msg;

  Future<void> _merge() async {
    final a = widget.venues.where((v) => v.id == _from).firstOrNull;
    final b = widget.venues.where((v) => v.id == _into).firstOrNull;
    if (a == null || b == null || a.id == b.id) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        content: Text('دمج «${_vname(a)}» في «${_vname(b)}»؟ سيُحذف «${_vname(a)}» وتنتقل مبارياته.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('إلغاء')),
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('دمج')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    setState(() {
      _busy = true;
      _msg = null;
    });
    try {
      final n = await _api.mergeVenue(context.read<AdminAuth>().token ?? '', a.id, b.id);
      if (!mounted) return;
      setState(() {
        _msg = (true, '✅ تم الدمج ونقل $n مباراة');
        _from = null;
      });
      await widget.onMerged();
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      setState(() => _msg = (false, e.toString().replaceFirst('Exception: ', '')));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return _card(Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text('🔀 دمج ملعبين مسجّلين مكررين',
            style: TextStyle(color: AppColors.white, fontWeight: FontWeight.bold)),
        const SizedBox(height: 4),
        Text('ينقل المباريات إلى الملعب الثاني ويحذف الأول (يُحتفظ برابط الخريطة).',
            style: TextStyle(color: AppColors.hint, fontSize: 11)),
        const SizedBox(height: 8),
        VenuePickerField(
          venues: widget.venues,
          value: _from,
          hint: '🔍 الملعب المكرر (سيُحذف)…',
          onChanged: (id) => setState(() {
            _from = id;
            if (_into == id) _into = null;
          }),
        ),
        const SizedBox(height: 6),
        VenuePickerField(
          venues: widget.venues.where((v) => v.id != _from).toList(),
          value: _into,
          hint: '🔍 يُدمج في…',
          onChanged: (id) => setState(() => _into = id),
        ),
        if (_msg != null) ...[
          const SizedBox(height: 6),
          Text(_msg!.$2, style: TextStyle(color: _msg!.$1 ? AppColors.green : AppColors.red, fontSize: 11)),
        ],
        const SizedBox(height: 8),
        FilledButton(
          style: FilledButton.styleFrom(backgroundColor: AppColors.aqua, foregroundColor: AppColors.darkBg),
          onPressed: _busy || _from == null || _into == null || _from == _into ? null : _merge,
          child: Text(_busy ? 'جارٍ الدمج…' : 'دمج'),
        ),
      ],
    ));
  }
}
