import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import '../../core/constants/app_colors.dart';
import '../../core/providers/admin_auth.dart';
import '../../core/services/admin_api.dart';
import '../../core/utils/arabic_fold.dart';

/// A match's venue text field that suggests registered directory venues as you
/// type (spelling-folded). Saving a directory name links the match to that venue
/// on the server, so picking from the list stops new spelling variants piling
/// up. Any other text is still accepted — it shows up in the cleanup tab.
class VenueAutocompleteField extends StatefulWidget {
  final TextEditingController controller;
  final InputDecoration decoration;
  final TextStyle? style;
  final ValueChanged<String>? onChanged;
  const VenueAutocompleteField({
    super.key,
    required this.controller,
    required this.decoration,
    this.style,
    this.onChanged,
  });

  @override
  State<VenueAutocompleteField> createState() => _VenueAutocompleteFieldState();
}

// Directory names, loaded once per app session and shared by every field.
Future<List<String>>? _directory;

class _VenueAutocompleteFieldState extends State<VenueAutocompleteField> {
  final _focus = FocusNode();
  List<String> _names = const [];

  @override
  void initState() {
    super.initState();
    final token = context.read<AdminAuth>().token ?? '';
    _directory ??= AdminApi()
        .listVenues(token)
        .then((vs) => {
              for (final v in vs)
                if ((v.nameAr ?? v.nameEn ?? '').trim().isNotEmpty) (v.nameAr ?? v.nameEn)!.trim()
            }.toList()
              ..sort())
        .catchError((_) {
      _directory = null;  // retry on the next field
      return <String>[];
    });
    _directory!.then((n) {
      if (mounted) setState(() => _names = n);
    });
    widget.controller.addListener(_onText);
  }

  void _onText() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    widget.controller.removeListener(_onText);
    _focus.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final text = widget.controller.text.trim();
    final registered = text.isNotEmpty && _names.any((n) => foldArabic(n) == foldArabic(text));
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        RawAutocomplete<String>(
          textEditingController: widget.controller,
          focusNode: _focus,
          optionsBuilder: (v) {
            final q = foldArabic(v.text);
            if (q.isEmpty) return const Iterable<String>.empty();
            return _names.where((n) => foldArabic(n).contains(q) && foldArabic(n) != q).take(8);
          },
          onSelected: (s) => widget.onChanged?.call(s),
          fieldViewBuilder: (context, ctrl, focus, onSubmit) => TextField(
            controller: ctrl,
            focusNode: focus,
            style: widget.style,
            decoration: widget.decoration,
            onChanged: widget.onChanged,
          ),
          optionsViewBuilder: (context, onSelected, options) => Align(
            alignment: AlignmentDirectional.topStart,
            child: Material(
              color: AppColors.cardBg,
              elevation: 6,
              borderRadius: BorderRadius.circular(10),
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 240, maxWidth: 320),
                child: ListView(
                  padding: EdgeInsets.zero,
                  shrinkWrap: true,
                  children: [
                    for (final o in options)
                      InkWell(
                        onTap: () => onSelected(o),
                        child: Padding(
                          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                          child: Text('🏟️ $o', style: TextStyle(color: AppColors.white, fontSize: 13)),
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ),
        ),
        if (text.isNotEmpty && _names.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 3, right: 4, left: 4),
            child: Text(
              registered ? '🔗 ملعب مسجّل — ستُربط المباراة به' : '⚠ اسم غير مسجّل — اختر من الاقتراحات',
              style: TextStyle(color: registered ? AppColors.green : AppColors.orange, fontSize: 10),
            ),
          ),
      ],
    );
  }
}
