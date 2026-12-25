import 'dart:io';

import 'package:flutter/material.dart';
import 'package:path_provider/path_provider.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart';
import '../../core/constants/app_colors.dart';
import '../../core/providers/admin_auth.dart';
import '../../core/providers/app_provider.dart';
import '../../core/services/admin_api.dart';
import 'admin_error.dart';

/// One ad's report over a date range — what the advertiser asks for — with its
/// split by platform and placement, and the same figures shared as a CSV file.
/// Mirrors the website's report in /admin/ads → الإحصائيات.
class AdminAdReportScreen extends StatefulWidget {
  final int adId;
  final String adName;
  const AdminAdReportScreen({
    super.key,
    required this.adId,
    required this.adName,
  });

  @override
  State<AdminAdReportScreen> createState() => _AdminAdReportScreenState();
}

class _AdminAdReportScreenState extends State<AdminAdReportScreen> {
  final _api = AdminApi();
  Map<String, dynamic>? _rep;
  String? _from;
  String? _to;
  bool _busy = false;
  bool _sharing = false;

  String get _token => context.read<AdminAuth>().token ?? '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  // Null dates = the server's default (the campaign so far); the answer fills them in.
  Future<void> _load() async {
    setState(() => _busy = true);
    try {
      final r = await _api.adReport(_token, widget.adId, from: _from, to: _to);
      if (!mounted) return;
      setState(() {
        _rep = r;
        _from = r['from']?.toString();
        _to = r['to']?.toString();
      });
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      showAdminError(context, e);
    }
    if (mounted) setState(() => _busy = false);
  }

  Future<void> _pick(bool isFrom) async {
    final cur =
        DateTime.tryParse((isFrom ? _from : _to) ?? '') ?? DateTime.now();
    final d = await showDatePicker(
      context: context,
      initialDate: cur,
      firstDate: DateTime(2024),
      lastDate: DateTime.now().add(const Duration(days: 366)),
    );
    if (d == null || !mounted) return;
    final s =
        '${d.year.toString().padLeft(4, '0')}-'
        '${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
    setState(() => isFrom ? _from = s : _to = s);
    _load();
  }

  Future<void> _shareCsv() async {
    setState(() => _sharing = true);
    try {
      final (name, bytes) = await _api.adReportCsv(
        _token,
        widget.adId,
        from: _from,
        to: _to,
      );
      final dir = await getTemporaryDirectory();
      final file = File('${dir.path}/$name');
      await file.writeAsBytes(bytes);
      await SharePlus.instance.share(
        ShareParams(files: [XFile(file.path, mimeType: 'text/csv')]),
      );
    } catch (e) {
      if (!mounted) return;
      if (handleAdminError(context, e)) return;
      showAdminError(context, e);
    }
    if (mounted) setState(() => _sharing = false);
  }

  static int _int(Object? v) => v is num ? v.toInt() : int.tryParse('$v') ?? 0;

  @override
  Widget build(BuildContext context) {
    final isAr = context.watch<AppProvider>().locale == 'ar';
    final rep = _rep;
    return Scaffold(
      backgroundColor: AppColors.darkBg,
      appBar: AppBar(
        backgroundColor: AppColors.cardBg,
        title: Text(widget.adName, overflow: TextOverflow.ellipsis),
        actions: [
          IconButton(
            tooltip: isAr ? 'تصدير CSV' : 'Export CSV',
            onPressed: rep == null || _sharing ? null : _shareCsv,
            icon: _sharing
                ? const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.ios_share),
          ),
        ],
      ),
      body: rep == null
          ? Center(
              child: _busy
                  ? const CircularProgressIndicator()
                  : OutlinedButton(
                      onPressed: _load,
                      child: Text(isAr ? 'إعادة' : 'Retry'),
                    ),
            )
          : ListView(
              padding: const EdgeInsets.all(12),
              children: [
                Row(
                  children: [
                    Expanded(
                      child: _dateBox(
                        isAr ? 'من' : 'From',
                        _from,
                        () => _pick(true),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: _dateBox(
                        isAr ? 'إلى' : 'To',
                        _to,
                        () => _pick(false),
                      ),
                    ),
                  ],
                ),
                if (_busy) const LinearProgressIndicator(minHeight: 2),
                const SizedBox(height: 12),
                _totals(rep['totals'] as Map? ?? const {}, isAr),
                const SizedBox(height: 12),
                _split(
                  isAr ? 'حسب المنصة' : 'By platform',
                  rep['by_platform'],
                  isAr ? _platformAr : _platformEn,
                ),
                const SizedBox(height: 12),
                _split(
                  isAr ? 'حسب مكان الظهور' : 'By placement',
                  rep['by_placement'],
                  isAr ? _placementAr : _placementEn,
                ),
                const SizedBox(height: 12),
                _days(rep['daily'], isAr),
              ],
            ),
    );
  }

  Widget _dateBox(String label, String? value, VoidCallback onTap) => InkWell(
    onTap: _busy ? null : onTap,
    borderRadius: BorderRadius.circular(10),
    child: Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: AppColors.cardBg,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: TextStyle(color: AppColors.hint, fontSize: 11)),
          Text(
            value ?? '—',
            textDirection: TextDirection.ltr,
            style: TextStyle(
              color: AppColors.white,
              fontWeight: FontWeight.bold,
            ),
          ),
        ],
      ),
    ),
  );

  Widget _totals(Map t, bool isAr) {
    Widget box(String v, String l, Color c) => Expanded(
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 12),
        decoration: BoxDecoration(
          color: AppColors.cardBg,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: AppColors.border),
        ),
        child: Column(
          children: [
            Text(
              v,
              style: TextStyle(
                color: c,
                fontSize: 18,
                fontWeight: FontWeight.bold,
              ),
            ),
            Text(l, style: TextStyle(color: AppColors.hint, fontSize: 10)),
          ],
        ),
      ),
    );
    return Row(
      children: [
        box(
          '${_int(t['impressions'])}',
          isAr ? 'مشاهدات' : 'Views',
          AppColors.aqua,
        ),
        const SizedBox(width: 8),
        box('${_int(t['clicks'])}', isAr ? 'نقرات' : 'Clicks', AppColors.green),
        const SizedBox(width: 8),
        box('${t['ctr'] ?? 0}%', isAr ? 'نسبة النقر' : 'CTR', AppColors.orange),
      ],
    );
  }

  static const _platformAr = {
    'web': 'الموقع',
    'android': 'تطبيق أندرويد',
    'ios': 'تطبيق iPhone',
    'unknown': 'غير معروف',
  };
  static const _platformEn = {
    'web': 'Website',
    'android': 'Android app',
    'ios': 'iPhone app',
    'unknown': 'Unknown',
  };
  static const _placementAr = {
    'interstitial': 'ملء الشاشة',
    'feed': 'بين المباريات',
    'ads_page': 'صفحة الإعلانات',
    'unknown': 'غير معروف',
  };
  static const _placementEn = {
    'interstitial': 'Fullscreen',
    'feed': 'Match feed',
    'ads_page': 'Ads page',
    'unknown': 'Unknown',
  };

  Widget _row(String label, int imp, int clk, Object? ctr) => Container(
    margin: const EdgeInsets.only(bottom: 6),
    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
    decoration: BoxDecoration(
      color: AppColors.cardBg,
      borderRadius: BorderRadius.circular(8),
      border: Border.all(color: AppColors.border),
    ),
    child: Row(
      children: [
        Expanded(
          child: Text(
            label,
            style: TextStyle(color: AppColors.white, fontSize: 13),
          ),
        ),
        Text('$imp 👁', style: TextStyle(color: AppColors.aqua, fontSize: 12)),
        const SizedBox(width: 10),
        Text('$clk 👆', style: TextStyle(color: AppColors.green, fontSize: 12)),
        if (ctr != null) ...[
          const SizedBox(width: 10),
          SizedBox(
            width: 48,
            child: Text(
              '$ctr%',
              textAlign: TextAlign.end,
              style: TextStyle(color: AppColors.orange, fontSize: 12),
            ),
          ),
        ],
      ],
    ),
  );

  Widget _split(String title, Object? raw, Map<String, String> labels) {
    final rows = (raw as List? ?? []).whereType<Map>().toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(title, style: TextStyle(color: AppColors.hint, fontSize: 12)),
        const SizedBox(height: 6),
        for (final r in rows)
          _row(
            labels[r['key']] ?? '${r['key']}',
            _int(r['impressions']),
            _int(r['clicks']),
            r['ctr'],
          ),
        if (rows.isEmpty) Text('—', style: TextStyle(color: AppColors.hint)),
      ],
    );
  }

  Widget _days(Object? raw, bool isAr) {
    final days = (raw as List? ?? [])
        .whereType<Map>()
        .where((d) => _int(d['impressions']) > 0 || _int(d['clicks']) > 0)
        .toList()
        .reversed
        .toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          isAr ? 'الأيام' : 'Days',
          style: TextStyle(color: AppColors.hint, fontSize: 12),
        ),
        const SizedBox(height: 6),
        for (final d in days)
          _row('${d['date']}', _int(d['impressions']), _int(d['clicks']), null),
        if (days.isEmpty)
          Text(
            isAr ? 'لا مشاهدات في هذه المدة' : 'No views in this period',
            style: TextStyle(color: AppColors.hint),
          ),
      ],
    );
  }
}
