import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../../core/constants/app_colors.dart';
import '../../core/providers/app_provider.dart';

/// The frame a picked photo is cropped to: a circle for people, a square for
/// logos. Both produce a square image; the circle is only the guide.
enum CropShape { circle, square }

/// Where the image sits relative to the frame: its top-left corner and the
/// on-screen pixels per image pixel.
@immutable
class CropView {
  final double scale;
  final Offset offset;
  const CropView(this.scale, this.offset);
}

/// Keep the frame covered: an image bigger than the frame can't be dragged
/// past an edge; a smaller one (a zoomed-out logo) stays inside it.
/// Same rule as the website's cropImage.tsx.
CropView clampCropView(CropView v, Size image, double frame) {
  double fit(double pos, double size) => size >= frame
      ? pos.clamp(frame - size, 0.0)
      : pos.clamp(0.0, frame - size);
  return CropView(v.scale, Offset(
    fit(v.offset.dx, image.width * v.scale),
    fit(v.offset.dy, image.height * v.scale),
  ));
}

/// Crop-before-upload, like setting a profile picture on Facebook or WhatsApp:
/// the photo is shown behind a frame, the user drags and pinches it into place,
/// and only the framed part is returned (PNG bytes, [_out] px square).
/// Mirrors web/src/components/ui/cropImage.tsx.
class ImageCropScreen extends StatefulWidget {
  final Uint8List bytes;
  final CropShape shape;
  const ImageCropScreen({super.key, required this.bytes, required this.shape});

  /// Returns the cropped PNG, or null if the user cancelled.
  static Future<Uint8List?> open(BuildContext context, Uint8List bytes, CropShape shape) =>
      Navigator.of(context).push<Uint8List>(MaterialPageRoute(
        fullscreenDialog: true,
        builder: (_) => ImageCropScreen(bytes: bytes, shape: shape),
      ));

  @override
  State<ImageCropScreen> createState() => _ImageCropScreenState();
}

const int _out = 800;      // output side, px — the server shrinks larger uploads anyway
const double _maxZoom = 5; // × the "fills the frame" scale

class _ImageCropScreenState extends State<ImageCropScreen> {
  ui.Image? _img;
  bool _failed = false;
  bool _saving = false;
  double _frame = 0;
  CropView? _view;

  // Gesture start state, for pan + pinch in one recognizer.
  CropView? _startView;
  Offset _startFocal = Offset.zero;

  @override
  void initState() {
    super.initState();
    _decode();
  }

  Future<void> _decode() async {
    try {
      final codec = await ui.instantiateImageCodec(widget.bytes);
      final frame = await codec.getNextFrame();
      if (mounted) setState(() => _img = frame.image);
    } catch (_) {
      if (mounted) setState(() => _failed = true);
    }
  }

  @override
  void dispose() {
    _img?.dispose();
    super.dispose();
  }

  Size get _imgSize => Size(_img!.width.toDouble(), _img!.height.toDouble());
  double get _cover => math.max(_frame / _imgSize.width, _frame / _imgSize.height);
  double get _contain => math.min(_frame / _imgSize.width, _frame / _imgSize.height);
  // A person's photo must fill the circle; a logo may shrink until it fits whole.
  double get _minScale => widget.shape == CropShape.circle ? _cover : _contain;
  double get _maxScale => _cover * _maxZoom;

  void _ensureView(double frame) {
    if (_img == null) return;
    if (_view != null && frame == _frame) return;
    _frame = frame;
    final s = widget.shape == CropShape.circle ? _cover : _contain;
    _view = CropView(s, Offset((frame - _imgSize.width * s) / 2, (frame - _imgSize.height * s) / 2));
  }

  /// Zoom to [next], keeping the image point under [focal] (frame coordinates) in place.
  void _zoomTo(double next, {Offset? focal, CropView? from}) {
    final v = from ?? _view!;
    final f = focal ?? Offset(_frame / 2, _frame / 2);
    final s = next.clamp(_minScale, _maxScale);
    final k = s / v.scale;
    setState(() => _view = clampCropView(CropView(s, f - (f - v.offset) * k), _imgSize, _frame));
  }

  Future<void> _save() async {
    final img = _img, v = _view;
    if (img == null || v == null) return;
    setState(() => _saving = true);
    try {
      final rec = ui.PictureRecorder();
      final canvas = Canvas(rec);
      final k = _out / _frame;
      canvas.drawImageRect(
        img,
        Rect.fromLTWH(0, 0, _imgSize.width, _imgSize.height),
        Rect.fromLTWH(v.offset.dx * k, v.offset.dy * k,
            _imgSize.width * v.scale * k, _imgSize.height * v.scale * k),
        Paint()..filterQuality = FilterQuality.high,
      );
      final out = await rec.endRecording().toImage(_out, _out);
      final data = await out.toByteData(format: ui.ImageByteFormat.png);
      out.dispose();
      if (!mounted) return;
      // The server flattens transparency onto white and re-encodes as JPEG.
      Navigator.of(context).pop(data?.buffer.asUint8List() ?? widget.bytes);
    } catch (_) {
      // A failed render must not lose the user's photo: upload it as picked.
      if (mounted) Navigator.of(context).pop(widget.bytes);
    }
  }

  @override
  Widget build(BuildContext context) {
    final isAr = context.watch<AppProvider>().locale == 'ar';
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black,
        foregroundColor: Colors.white,
        title: Text(isAr ? 'ضبط الصورة' : 'Adjust photo'),
      ),
      body: SafeArea(
        child: _failed
            ? Center(
                child: Text(isAr ? 'تعذّر فتح الصورة' : 'Could not open the photo',
                    style: const TextStyle(color: Colors.white)))
            : _img == null
                ? const Center(child: CircularProgressIndicator())
                : _editor(isAr),
      ),
    );
  }

  Widget _editor(bool isAr) {
    return Column(children: [
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
        child: Text(
          isAr
              ? 'اسحب الصورة لتحريكها، وكبّر أو صغّر بإصبعين، ثم احفظ. سيظهر ما داخل الإطار فقط.'
              : 'Drag to move, pinch to zoom, then save. Only what is inside the frame is kept.',
          textAlign: TextAlign.center,
          style: const TextStyle(color: Colors.white70, fontSize: 13),
        ),
      ),
      Expanded(
        child: LayoutBuilder(builder: (context, c) {
          final frame = math.min(c.maxWidth - 48, c.maxHeight - 48).clamp(160.0, 420.0);
          _ensureView(frame);
          final v = _view!;
          final left = (c.maxWidth - frame) / 2, top = (c.maxHeight - frame) / 2;
          return GestureDetector(
            behavior: HitTestBehavior.opaque,
            onScaleStart: (d) {
              _startView = _view;
              _startFocal = d.localFocalPoint - Offset(left, top);
            },
            onScaleUpdate: (d) {
              final start = _startView;
              if (start == null) return;
              final focal = d.localFocalPoint - Offset(left, top);
              final s = (start.scale * d.scale).clamp(_minScale, _maxScale);
              // The image point that was under the fingers stays under them.
              final imgPt = (_startFocal - start.offset) / start.scale;
              setState(() => _view = clampCropView(CropView(s, focal - imgPt * s), _imgSize, _frame));
            },
            child: Stack(children: [
              Positioned(
                left: left + v.offset.dx,
                top: top + v.offset.dy,
                width: _imgSize.width * v.scale,
                height: _imgSize.height * v.scale,
                child: RawImage(image: _img, fit: BoxFit.fill, filterQuality: FilterQuality.medium),
              ),
              Positioned.fill(
                child: IgnorePointer(
                  child: CustomPaint(painter: _FramePainter(Rect.fromLTWH(left, top, frame, frame), widget.shape)),
                ),
              ),
            ]),
          );
        }),
      ),
      Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16),
        child: Directionality(
          textDirection: TextDirection.ltr,
          child: Row(children: [
            IconButton(
              onPressed: () => _zoomTo(_view!.scale / 1.2),
              icon: const Icon(Icons.zoom_out, color: Colors.white),
              tooltip: isAr ? 'تصغير' : 'Zoom out',
            ),
            Expanded(
              child: Slider(
                // Log scale, so each step feels the same size.
                value: _maxScale > _minScale
                    ? (math.log(_view!.scale / _minScale) / math.log(_maxScale / _minScale)).clamp(0.0, 1.0)
                    : 0,
                onChanged: (t) => _zoomTo(_minScale * math.pow(_maxScale / _minScale, t)),
                activeColor: AppColors.aqua,
              ),
            ),
            IconButton(
              onPressed: () => _zoomTo(_view!.scale * 1.2),
              icon: const Icon(Icons.zoom_in, color: Colors.white),
              tooltip: isAr ? 'تكبير' : 'Zoom in',
            ),
          ]),
        ),
      ),
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 16),
        child: Row(children: [
          Expanded(
            child: FilledButton(
              onPressed: _saving ? null : _save,
              style: FilledButton.styleFrom(
                backgroundColor: AppColors.aqua,
                padding: const EdgeInsets.symmetric(vertical: 14),
              ),
              child: _saving
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : Text(isAr ? 'حفظ' : 'Save', style: const TextStyle(fontWeight: FontWeight.bold)),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: OutlinedButton(
              onPressed: _saving ? null : () => Navigator.of(context).pop(),
              style: OutlinedButton.styleFrom(
                foregroundColor: Colors.white70,
                side: const BorderSide(color: Colors.white38),
                padding: const EdgeInsets.symmetric(vertical: 14),
              ),
              child: Text(isAr ? 'إلغاء' : 'Cancel'),
            ),
          ),
        ]),
      ),
    ]);
  }
}

/// Dims everything outside the frame and outlines it.
class _FramePainter extends CustomPainter {
  final Rect frame;
  final CropShape shape;
  _FramePainter(this.frame, this.shape);

  @override
  void paint(Canvas canvas, Size size) {
    final hole = Path();
    if (shape == CropShape.circle) {
      hole.addOval(frame);
    } else {
      hole.addRRect(RRect.fromRectAndRadius(frame, const Radius.circular(6)));
    }
    final dim = Path()
      ..fillType = PathFillType.evenOdd
      ..addRect(Offset.zero & size)
      ..addPath(hole, Offset.zero);
    canvas.drawPath(dim, Paint()..color = Colors.black.withValues(alpha: 0.6));
    canvas.drawPath(
        hole,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2
          ..color = Colors.white.withValues(alpha: 0.9));
  }

  @override
  bool shouldRepaint(_FramePainter old) => old.frame != frame || old.shape != shape;
}
