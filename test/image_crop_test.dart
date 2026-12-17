import 'dart:ui';

import 'package:flutter_test/flutter_test.dart';
import 'package:youthscores/screens/admin/image_crop_screen.dart';

void main() {
  const frame = 300.0;

  test('an image bigger than the frame cannot be dragged past an edge', () {
    // 600x400 image at scale 1: may sit anywhere from x -300..0, y -100..0.
    const img = Size(600, 400);
    expect(clampCropView(const CropView(1, Offset(50, 50)), img, frame).offset, Offset.zero);
    expect(clampCropView(const CropView(1, Offset(-900, -900)), img, frame).offset,
        const Offset(-300, -100));
    expect(clampCropView(const CropView(1, Offset(-120, -40)), img, frame).offset,
        const Offset(-120, -40));
  });

  test('a zoomed-out logo stays inside the frame', () {
    // 600x200 logo at scale 0.5 → 300x100: x is fixed at 0, y within 0..200.
    const img = Size(600, 200);
    expect(clampCropView(const CropView(0.5, Offset(30, -50)), img, frame).offset, Offset.zero);
    expect(clampCropView(const CropView(0.5, Offset(0, 500)), img, frame).offset,
        const Offset(0, 200));
  });
}
