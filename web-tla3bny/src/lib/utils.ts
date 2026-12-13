// Minimal date helpers used by the tla3bny components (a trimmed copy of the
// youthscores web utils — only what this app needs).

export function todayStr(): string {
  const t = new Date();
  return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, '0')}-${String(t.getDate()).padStart(2, '0')}`;
}

export function shiftDay(dateStr: string, days: number): string {
  const d = new Date(dateStr + 'T00:00:00');
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

// A fixture whose kickoff time isn't set yet. The backend stores a midnight
// (00:00) time to mean "date known, kick-off TBD", so treat that and an empty
// string alike. Shared by the home feed (these sort last in their day) and the
// match row (labelled instead of printing a misleading 00:00).
export function isKickoffTbd(time: string | undefined | null): boolean {
  return !time || time === '00:00' || time === '00:00:00';
}

/** What to print where a kickoff time goes: the HH:MM, or a short TBD label
 *  when the time isn't known yet. */
export function kickoffTimeLabel(time: string | null | undefined, locale: string): string {
  return isKickoffTbd(time) ? (locale === 'ar' ? 'الوقت غير محدد' : 'Time TBD') : time!;
}

/** "in 3d" / "بعد ٣ أيام" until kickoff, or null once it has started. */
export function countdownLabel(date: string, time: string, locale: string): string | null {
  if (!date) return null;  // no date yet (TBD) — nothing to count down to
  if (isKickoffTbd(time)) return null;  // date known but kickoff TBD — don't count to midnight
  try {
    const [y, mo, d] = date.split('-').map(Number);
    const [h = 0, mi = 0] = (time || '').split(':').map(Number);
    const matchDt = new Date(y, mo - 1, d, h, mi);
    const now = new Date();
    if (matchDt <= now) return null;
    const diff = matchDt.getTime() - now.getTime();
    const isAr = locale === 'ar';
    // Calendar-day distance (not raw 24h periods) so a Friday match viewed on
    // Wednesday evening doesn't show "Tomorrow" just because <48h remain.
    const todayMidnight = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const matchMidnight = new Date(y, mo - 1, d);
    const calDays = Math.round((matchMidnight.getTime() - todayMidnight.getTime()) / 86400000);
    const hours = Math.floor(diff / 3600000);
    const mins = Math.floor(diff / 60000);
    if (calDays >= 2) return isAr ? `بعد ${calDays} أيام` : `in ${calDays}d`;
    if (calDays === 1) return isAr ? 'غداً' : 'Tomorrow';
    if (hours >= 1) return isAr ? `بعد ${hours}س` : `in ${hours}h`;
    if (mins >= 1) return isAr ? `بعد ${mins}د` : `in ${mins}m`;
    return isAr ? 'قريباً' : 'Soon';
  } catch { return null; }
}

/** Sort sub-competitions by age_category year ascending (2013 → 2014 → 2015). */
export function sortAges<T extends { age_category?: string | null }>(ages: T[]): T[] {
  return [...ages].sort((a, b) => {
    const ya = parseInt(a.age_category ?? '0', 10) || 0;
    const yb = parseInt(b.age_category ?? '0', 10) || 0;
    return ya - yb;
  });
}

/** Display label for a sub-competition: "Class A · 2014" if named, or "2014". */
export function subCompLabel(a: { name?: string | null; age_category?: string | null }): string {
  return a.name ? `${a.name} · ${a.age_category}` : (a.age_category ?? '—');
}

/**
 * Allow only web-safe schemes for admin/academy-supplied link fields before they
 * go into an <a href>. Blocks `javascript:`/`data:` (stored-XSS vectors). Bare
 * domains are upgraded to https; anything else → undefined so callers drop the href.
 */
export function safeUrl(u: string | null | undefined): string | undefined {
  if (!u) return undefined;
  const s = u.trim();
  if (!s) return undefined;
  if (/^(https?:|mailto:|tel:)/i.test(s)) return s;
  if (/^[a-z0-9-]+(\.[a-z0-9-]+)+([/?#].*)?$/i.test(s)) return `https://${s}`;
  return undefined;
}

export function formatMatchDate(dateStr: string, locale: string): string {
  if (!dateStr) return locale === 'ar' ? 'غير محدد' : 'TBD';
  try {
    // Build a *local* date from the Y-M-D parts: `new Date('2026-09-01')` parses
    // as UTC midnight, so behind UTC the printed weekday/day would land a day early.
    // slice(0, 10): tolerate a full timestamp from any caller.
    const [y, mo, d] = dateStr.slice(0, 10).split('-').map(Number);
    const dt = new Date(y, (mo || 1) - 1, d || 1);
    const today = todayStr();
    const dayStr = (offset: number) => {
      const t = new Date(); t.setDate(t.getDate() + offset);
      return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, '0')}-${String(t.getDate()).padStart(2, '0')}`;
    };
    if (dateStr === today) return locale === 'ar' ? 'اليوم' : 'Today';
    if (dateStr === dayStr(1)) return locale === 'ar' ? 'غداً' : 'Tomorrow';
    if (dateStr === dayStr(-1)) return locale === 'ar' ? 'أمس' : 'Yesterday';
    return dt.toLocaleDateString(locale === 'ar' ? 'ar-EG' : 'en-US', { weekday: 'long', day: 'numeric', month: 'long' });
  } catch { return dateStr; }
}

/** "37 مباراة" / "37 matches", with the Arabic number agreement (مباراتان for
 *  two, مباريات for three to ten). Same wording as youthscores. */
export function matchCountLabel(n: number, locale: string): string {
  if (locale !== 'ar') return `${n} ${n === 1 ? 'match' : 'matches'}`;
  if (n === 1) return 'مباراة واحدة';
  if (n === 2) return 'مباراتان';
  if (n >= 3 && n <= 10) return `${n} مباريات`;
  return `${n} مباراة`;
}
