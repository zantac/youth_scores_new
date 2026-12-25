import 'package:flutter_test/flutter_test.dart';
import 'package:youthscores/core/utils/cairo_time.dart';

void main() {
  DateTime d(int y, int m, int day) => DateTime(y, m, day);

  test('winter: UTC+2', () {
    expect(cairoToday(DateTime.utc(2026, 12, 24, 21, 59)), d(2026, 12, 24));
    expect(cairoToday(DateTime.utc(2026, 12, 24, 22, 0)), d(2026, 12, 25));
  });

  test('summer: UTC+3', () {
    expect(cairoToday(DateTime.utc(2026, 7, 10, 20, 59)), d(2026, 7, 10));
    expect(cairoToday(DateTime.utc(2026, 7, 10, 21, 0)), d(2026, 7, 11));
  });

  test('switch days in 2026: last Friday of April, last Thursday of October', () {
    // DST starts Fri 24 Apr 2026 00:00 local = Thu 23 Apr 22:00 UTC.
    expect(cairoToday(DateTime.utc(2026, 4, 23, 21, 30)), d(2026, 4, 23));
    expect(cairoToday(DateTime.utc(2026, 4, 23, 22, 30)), d(2026, 4, 24));
    // DST ends after Thu 29 Oct 2026 24:00 local = 21:00 UTC; at 21:30 UTC
    // it is 23:30 on the 29th again (UTC+2).
    expect(cairoToday(DateTime.utc(2026, 10, 29, 20, 30)), d(2026, 10, 29));
    expect(cairoToday(DateTime.utc(2026, 10, 29, 21, 30)), d(2026, 10, 29));
    expect(cairoToday(DateTime.utc(2026, 10, 29, 22, 0)), d(2026, 10, 30));
  });
}
