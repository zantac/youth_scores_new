/// Today's date in Cairo, whatever the phone's own time zone.
///
/// The server decides by Cairo dates (ad start/end, match days), so a phone set
/// to another zone, or a cached config read just after midnight, must compare
/// against the same day. Egypt's rule since 2023 is UTC+2, and UTC+3 from the
/// last Friday of April (00:00) to the end of the last Thursday of October. The
/// tz database isn't bundled, so the rule is written out here; if Egypt changes
/// it, update this function.
DateTime cairoToday([DateTime? now]) {
  final utc = (now ?? DateTime.now()).toUtc();
  final y = utc.year;
  // Starts at local 00:00 (UTC+2) on the last Friday of April = 22:00 UTC the day before.
  final startFri = _lastWeekday(y, 4, DateTime.friday);
  final dstStart = startFri.subtract(const Duration(hours: 2));
  // Ends at local 24:00 (UTC+3) on the last Thursday of October = 21:00 UTC that day.
  final endThu = _lastWeekday(y, 10, DateTime.thursday);
  final dstEnd = endThu.add(const Duration(hours: 21));
  final dst = !utc.isBefore(dstStart) && utc.isBefore(dstEnd);
  final local = utc.add(Duration(hours: dst ? 3 : 2));
  return DateTime(local.year, local.month, local.day);
}

/// The last [weekday] of [month] in [year], at 00:00 UTC.
DateTime _lastWeekday(int year, int month, int weekday) {
  final last = DateTime.utc(year, month + 1, 0);
  return last.subtract(Duration(days: (last.weekday - weekday) % 7));
}
