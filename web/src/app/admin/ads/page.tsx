'use client';
import { useState, useEffect, useCallback } from 'react';
import AdminShell from '@/components/admin/AdminShell';
import { Field, inputCls } from '@/components/admin/formKit';
import { todayStr, waAdLink } from '@/lib/utils';
import { useAdminAuth } from '@/context/AdminAuthContext';
import {
  apiListAds, apiCreateAd, apiUpdateAd, apiDeleteAd, apiAdStats, apiUploadImage,
  apiGetAdSettings, apiSetAdSettings, apiAdReport, apiDownloadAdCsv,
  type AdminAd, type AdStatRow, type AdDailyRow, type AdReport, type AdSplitRow,
} from '@/lib/adminApi';

export default function AdminAdsPage() {
  return <AdminShell title="الإعلانات" requireEditor><AdsGate /></AdminShell>;
}

// Same editor-permission gate the news/venues page uses, so a viewer-only
// account sees the lock screen rather than a create form that would 403 on save.
function AdsGate() {
  const { canEdit } = useAdminAuth();
  if (!canEdit) {
    return (
      <div className="bg-cardBg border border-bdr rounded-2xl p-8 text-center">
        <p className="text-3xl mb-3">🔒</p>
        <p className="text-text text-sm font-bold">تحتاج صلاحية «محرّر» أو أعلى</p>
        <p className="text-hint text-xs mt-2">تواصل مع المدير العام لترقية حسابك.</p>
      </div>
    );
  }
  return <AdsTab />;
}

// An ad carries just one image (shown full-screen), so this is the single-image
// counterpart of ImagePicker: a URL field plus a device upload.
function SingleImage({ token, value, onChange }: { token: string; value: string; onChange: (v: string) => void }) {
  const [busy, setBusy] = useState(false);
  return (
    <div className="flex items-center gap-3">
      {value
        ? <img src={value} alt="" className="w-16 h-16 rounded-lg object-cover bg-darkBg border border-bdr flex-shrink-0" />
        : <div className="w-16 h-16 rounded-lg bg-darkBg border border-bdr grid place-items-center text-xl flex-shrink-0">📢</div>}
      <div className="flex-1 space-y-2">
        <input value={value} onChange={e => onChange(e.target.value)} dir="ltr" placeholder="رابط الصورة https://…" className={inputCls} />
        <div className="flex gap-2">
          <label className="flex-1 text-center border border-dashed border-aqua/40 rounded-lg py-1.5 text-aqua text-xs font-bold cursor-pointer hover:bg-aqua/5">
            {busy ? 'جارٍ الرفع…' : '📤 رفع صورة'}
            <input type="file" accept="image/*" hidden disabled={busy}
              onChange={async e => { const file = e.target.files?.[0]; if (!file) return; setBusy(true); try { onChange(await apiUploadImage(token, file)); } finally { setBusy(false); e.target.value = ''; } }} />
          </label>
          {value && <button type="button" onClick={() => onChange('')} className="text-loss text-xs font-bold border border-loss/40 rounded-lg px-3">حذف الصورة</button>}
        </div>
      </div>
    </div>
  );
}

// First-party ad analytics: per-ad totals + a 30-day trend. `embedded` shows it
// as its own always-open panel (the الإحصائيات sub-tab); otherwise it's a
// collapsible section that loads on first open.
function AdStats({ token, embedded = false }: { token: string; embedded?: boolean }) {
  const [open, setOpen] = useState(embedded);
  const [data, setData] = useState<{ ads: AdStatRow[]; daily: AdDailyRow[] } | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // Which day the chart is reading out (null = default to the latest day), and
  // whether the full per-day breakdown list is expanded.
  const [selDay, setSelDay] = useState<number | null>(null);
  const [showDaily, setShowDaily] = useState(false);
  // An ad picked from the list opens its own report in place of the overview.
  const [reportAd, setReportAd] = useState<number | null>(null);

  const load = useCallback(() => {
    setLoading(true); setErr(null);
    apiAdStats(token).then(setData).catch(e => setErr(e instanceof Error ? e.message : 'خطأ')).finally(() => setLoading(false));
  }, [token]);

  // In its own tab, fetch straight away instead of waiting for a click.
  useEffect(() => { if (embedded) load(); }, [embedded, load]);

  const toggle = () => { const n = !open; setOpen(n); if (n && !data) load(); };

  const totalImpr = data?.ads.reduce((s, a) => s + a.impressions, 0) ?? 0;
  const totalClk  = data?.ads.reduce((s, a) => s + a.clicks, 0) ?? 0;
  const ctr = totalImpr ? (totalClk / totalImpr * 100) : 0;
  const maxDaily = Math.max(1, ...(data?.daily.map(d => d.impressions) ?? [1]));

  return (
    <div className="bg-cardBg border border-bdr rounded-xl overflow-hidden">
      {!embedded && (
        <button onClick={toggle} className="w-full flex items-center justify-between px-4 py-3 text-start">
          <span className="text-text font-bold text-sm">📊 إحصائيات الإعلانات</span>
          <span className={`text-hint transition-transform ${open ? 'rotate-90' : ''}`}>›</span>
        </button>
      )}
      {open && (
        <div className={`px-4 pb-4 space-y-3 ${embedded ? 'pt-4' : 'border-t border-bdr pt-3'}`}>
          {loading && <p className="text-hint text-sm text-center py-3">جارٍ التحميل…</p>}
          {err && <p className="text-loss text-sm text-center py-2">{err}</p>}
          {reportAd != null && <AdReportView token={token} adId={reportAd} onBack={() => setReportAd(null)} />}
          {data && !loading && reportAd == null && (<>
            <div className="grid grid-cols-3 gap-2">
              <StatBox label="مشاهدات" value={totalImpr} color="text-aqua" />
              <StatBox label="نقرات" value={totalClk} color="text-win" />
              <StatBox label="نسبة النقر" value={`${ctr.toFixed(1)}%`} color="text-gold" />
            </div>
            {data.daily.length > 0 && (() => {
              // Daily bars, one per calendar day (the series is zero-filled server
              // side). Hover (desktop) or tap (mobile) a bar to read that day's
              // exact date, views and clicks — the sparkline before this showed no
              // numbers, so a day's value couldn't be read. A short bar with a
              // faded tone still marks a zero day so the timeline stays continuous.
              const n = data.daily.length;
              const idx = selDay != null && selDay < n ? selDay : n - 1; // default: latest
              const cur = data.daily[idx];
              const md = (s: string) => s.slice(5); // MM-DD
              const activeDays = [...data.daily].reverse().filter(d => d.impressions || d.clicks);
              return (
                <div>
                  <div className="flex items-center justify-between mb-1 gap-2">
                    <p className="text-hint text-[11px] flex-shrink-0">آخر 30 يوم</p>
                    <p className="text-[11px] tnum text-end truncate">
                      <span className="text-hint" dir="ltr">{cur.date}</span>{' · '}
                      <span className="text-aqua font-bold">{cur.impressions}</span>
                      <span className="text-hint"> مشاهدة</span>{' · '}
                      <span className="text-win font-bold">{cur.clicks}</span>
                      <span className="text-hint"> نقرة</span>
                    </p>
                  </div>
                  <div className="bg-darkBg border border-bdr rounded-lg p-2">
                    <div className="flex items-end gap-[2px] h-20" dir="ltr">
                      {data.daily.map((d, i) => {
                        const on = i === idx;
                        const zero = d.impressions === 0;
                        return (
                          <button key={d.date} type="button"
                            onMouseEnter={() => setSelDay(i)} onFocus={() => setSelDay(i)}
                            onClick={() => setSelDay(i)}
                            title={`${d.date}: ${d.impressions} مشاهدة · ${d.clicks} نقرة`}
                            className="flex-1 h-full flex items-end min-w-0 group">
                            <span
                              className={`w-full rounded-t-sm transition-colors ${on ? 'bg-aqua' : 'bg-aqua/40 group-hover:bg-aqua/70'} ${zero ? 'opacity-30' : ''}`}
                              style={{ height: `${Math.max(3, (d.impressions / maxDaily) * 100)}%` }} />
                          </button>
                        );
                      })}
                    </div>
                    <div className="flex justify-between mt-1 text-hint text-[9px] tnum" dir="ltr">
                      <span>{md(data.daily[0].date)}</span>
                      <span>{md(data.daily[Math.floor(n / 2)].date)}</span>
                      <span>{md(data.daily[n - 1].date)}</span>
                    </div>
                  </div>
                  <button onClick={() => setShowDaily(s => !s)} className="text-aqua text-[11px] font-bold mt-1">
                    {showDaily ? '▾ إخفاء التفاصيل اليومية' : '▸ عرض التفاصيل اليومية'}
                  </button>
                  {showDaily && (
                    <div className="mt-1 max-h-44 overflow-auto space-y-1">
                      {activeDays.map(d => (
                        <div key={d.date} className="flex items-center gap-2 text-[11px] tnum bg-darkBg border border-bdr rounded px-2 py-1">
                          <span className="text-hint flex-1" dir="ltr">{d.date}</span>
                          <span className="text-aqua">{d.impressions} 👁</span>
                          <span className="text-win">{d.clicks} 👆</span>
                        </div>
                      ))}
                      {activeDays.length === 0 && (
                        <p className="text-hint text-[11px] text-center py-1">لا مشاهدات في آخر 30 يوم</p>
                      )}
                    </div>
                  )}
                </div>
              );
            })()}
            <div className="space-y-1.5">
              {data.ads.length > 0 && <p className="text-hint text-[11px]">اضغط على إعلان لتقريره وتصديره CSV</p>}
              {data.ads.map(a => (
                <button key={a.id} type="button" onClick={() => setReportAd(a.id)}
                  className="w-full flex items-center gap-2 bg-darkBg border border-bdr rounded-lg px-3 py-2 text-start hover:border-aqua/50">
                  <span className="flex-1 text-text text-sm truncate">{a.name}</span>
                  <span className="text-aqua text-xs tnum">{a.impressions} 👁</span>
                  <span className="text-win text-xs tnum">{a.clicks} 👆</span>
                  <span className="text-gold text-xs tnum w-12 text-end">{a.ctr}%</span>
                  <span className="text-hint text-xs">‹</span>
                </button>
              ))}
              {data.ads.length === 0 && <p className="text-hint text-sm text-center py-2">لا بيانات بعد</p>}
            </div>
            <button onClick={load} className="text-aqua text-xs font-bold">↻ تحديث</button>
          </>)}
        </div>
      )}
    </div>
  );
}

const PLATFORM_LABEL: Record<string, string> = {
  web: 'الموقع', android: 'تطبيق أندرويد', ios: 'تطبيق iPhone', unknown: 'غير معروف',
};
const PLACEMENT_LABEL: Record<string, string> = {
  interstitial: 'ملء الشاشة', feed: 'بين المباريات', ads_page: 'صفحة الإعلانات', unknown: 'غير معروف',
};

// One ad's report over a date range — what the advertiser asks for — with its
// split by platform and placement, and the same figures as a CSV file.
function AdReportView({ token, adId, onBack }: { token: string; adId: number; onBack: () => void }) {
  const [rep, setRep] = useState<AdReport | null>(null);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  // Empty dates = the server's default (the campaign so far); the answer fills them in.
  const load = useCallback((f?: string, t?: string) => {
    setBusy(true); setErr(null);
    apiAdReport(token, adId, f, t)
      .then(r => { setRep(r); setFrom(r.from); setTo(r.to); })
      .catch(e => setErr(e instanceof Error ? e.message : 'خطأ'))
      .finally(() => setBusy(false));
  }, [token, adId]);
  useEffect(() => { load(); }, [load]);

  const csv = async () => {
    setErr(null);
    try { await apiDownloadAdCsv(token, adId, from, to); }
    catch (e) { setErr(e instanceof Error ? e.message : 'خطأ'); }
  };

  const split = (title: string, rows: AdSplitRow[], labels: Record<string, string>) => (
    <div>
      <p className="text-hint text-[11px] mb-1">{title}</p>
      <div className="space-y-1">
        {rows.map(r => (
          <div key={r.key} className="flex items-center gap-2 text-xs tnum bg-darkBg border border-bdr rounded px-2 py-1.5">
            <span className="flex-1 text-text">{labels[r.key] ?? r.key}</span>
            <span className="text-aqua">{r.impressions} 👁</span>
            <span className="text-win">{r.clicks} 👆</span>
            <span className="text-gold w-12 text-end">{r.ctr}%</span>
          </div>
        ))}
        {rows.length === 0 && <p className="text-hint text-[11px]">لا بيانات</p>}
      </div>
    </div>
  );

  const days = rep ? [...rep.daily].reverse().filter(d => d.impressions || d.clicks) : [];
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <button onClick={onBack} className="text-aqua text-xs font-bold">› كل الإعلانات</button>
        <p className="flex-1 text-text font-bold text-sm truncate text-end">{rep?.ad.name}</p>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <Field label="من"><input type="date" value={from} onChange={e => setFrom(e.target.value)} className={inputCls} /></Field>
        <Field label="إلى"><input type="date" value={to} onChange={e => setTo(e.target.value)} className={inputCls} /></Field>
      </div>
      <div className="flex gap-2">
        <button onClick={() => load(from, to)} disabled={busy}
          className="flex-1 bg-aqua text-on-accent text-sm font-bold rounded-xl py-2 disabled:opacity-50">
          {busy ? 'جارٍ التحميل…' : 'عرض'}
        </button>
        <button onClick={csv} disabled={!rep || busy}
          className="flex-1 border border-aqua/40 bg-aqua/10 text-aqua text-sm font-bold rounded-xl py-2 disabled:opacity-50">
          ⬇ تصدير CSV
        </button>
      </div>
      {err && <p className="text-loss text-sm text-center">{err}</p>}
      {rep && (<>
        <div className="grid grid-cols-3 gap-2">
          <StatBox label="مشاهدات" value={rep.totals.impressions} color="text-aqua" />
          <StatBox label="نقرات" value={rep.totals.clicks} color="text-win" />
          <StatBox label="نسبة النقر" value={`${rep.totals.ctr.toFixed(1)}%`} color="text-gold" />
        </div>
        {split('حسب المنصة', rep.by_platform, PLATFORM_LABEL)}
        {split('حسب مكان الظهور', rep.by_placement, PLACEMENT_LABEL)}
        <div>
          <p className="text-hint text-[11px] mb-1">الأيام ({rep.from} → {rep.to})</p>
          <div className="max-h-60 overflow-auto space-y-1">
            {days.map(d => (
              <div key={d.date} className="flex items-center gap-2 text-[11px] tnum bg-darkBg border border-bdr rounded px-2 py-1">
                <span className="text-hint flex-1" dir="ltr">{d.date}</span>
                <span className="text-aqua">{d.impressions} 👁</span>
                <span className="text-win">{d.clicks} 👆</span>
              </div>
            ))}
            {days.length === 0 && <p className="text-hint text-[11px] text-center py-1">لا مشاهدات في هذه المدة</p>}
          </div>
        </div>
      </>)}
    </div>
  );
}

function StatBox({ label, value, color }: { label: string; value: number | string; color: string }) {
  return (
    <div className="bg-darkBg border border-bdr rounded-lg py-3 text-center">
      <p className={`font-extrabold text-xl tnum ${color}`}>{value}</p>
      <p className="text-hint text-[10px] mt-0.5">{label}</p>
    </div>
  );
}

// How often the fullscreen ad may interrupt. One rule on the server that the
// website and the app both follow, so it changes without an app release.
function AdSettingsBox({ token }: { token: string }) {
  const [gap, setGap] = useState('');
  const [countdown, setCountdown] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    apiGetAdSettings(token).then(s => {
      setGap(String(s.interstitial_gap_minutes));
      setCountdown(String(s.countdown_seconds));
    }).catch(() => {});
  }, [token]);

  const save = async () => {
    setBusy(true); setMsg(null);
    try {
      const s = await apiSetAdSettings(token, {
        interstitial_gap_minutes: Number(gap), countdown_seconds: Number(countdown),
      });
      setGap(String(s.interstitial_gap_minutes));
      setCountdown(String(s.countdown_seconds));
      setMsg({ ok: true, text: 'تم الحفظ' });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : 'خطأ' });
    } finally { setBusy(false); }
  };

  return (
    <div className="bg-cardBg border border-bdr rounded-2xl p-4 space-y-3">
      <p className="text-text font-bold text-sm">⏱️ إعلان ملء الشاشة — الموقع والتطبيق</p>
      <div className="grid grid-cols-2 gap-3">
        <Field label="أقل مدة بين إعلانين (دقيقة)">
          <input type="number" min={0} max={1440} inputMode="numeric" value={gap}
            onChange={e => setGap(e.target.value)} className={inputCls} />
        </Field>
        <Field label="العدّ قبل الإغلاق (ثانية)">
          <input type="number" min={0} max={30} inputMode="numeric" value={countdown}
            onChange={e => setCountdown(e.target.value)} className={inputCls} />
        </Field>
      </div>
      <p className="text-hint text-[11px]">0 دقيقة = يظهر عند فتح كل بطولة.</p>
      <div className="flex items-center gap-3">
        <button onClick={save} disabled={busy || gap === '' || countdown === ''}
          className="bg-aqua text-on-accent text-sm font-bold rounded-xl px-4 py-2 disabled:opacity-50">
          {busy ? 'جارٍ الحفظ…' : 'حفظ'}
        </button>
        {msg && <p className={`text-xs ${msg.ok ? 'text-win' : 'text-loss'}`}>{msg.text}</p>}
      </div>
    </div>
  );
}

function AdsTab() {
  const { token } = useAdminAuth();
  const [items, setItems] = useState<AdminAd[]>([]);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState<AdminAd | null>(null);
  // Three sub-tabs: manage (form + list), stats (analytics), settings (how
  // often the fullscreen ad may show) — the same three as the app's admin.
  const [sub, setSub] = useState<'manage' | 'stats' | 'settings'>('manage');

  const load = useCallback(() => {
    if (!token) return;
    apiListAds(token).then(setItems).catch(() => {}).finally(() => setLoading(false));
  }, [token]);
  useEffect(() => { load(); }, [load]);

  const today = todayStr();

  return (
    <div className="space-y-4">
      <div className="flex gap-2">
        {([['manage', '📢 الإعلانات'], ['stats', '📊 الإحصائيات'], ['settings', '⚙️ الإعدادات']] as const).map(([v, l]) => (
          <button key={v} onClick={() => setSub(v)}
            className={`flex-1 text-sm font-bold py-2.5 rounded-xl border transition-colors ${sub === v ? 'bg-aqua text-on-accent border-transparent' : 'bg-cardBg border-bdr text-teal'}`}>
            {l}
          </button>
        ))}
      </div>

      {sub === 'stats' ? (
        token && <AdStats token={token} embedded />
      ) : sub === 'settings' ? (
        token && <AdSettingsBox token={token} />
      ) : (
        <div className="space-y-5">
          {editing
            ? <AdForm key={editing.id} token={token!} ad={editing} onCancel={() => setEditing(null)}
                onSaved={() => { setEditing(null); load(); }} />
            : <AdForm token={token!} onSaved={load} />}
          <div>
            <p className="text-text font-bold text-sm mb-2">الإعلانات {!loading && `(${items.length})`}</p>
            {loading ? <p className="text-hint text-sm text-center py-4">جارٍ التحميل…</p> : (
              <div className="space-y-2">
                {items.map(a => {
                  const expired = !!a.expire_date && a.expire_date < today;
                  return (
                    <div key={a.id} className={`bg-gradient-to-b from-cardBg to-cardBg2 border rounded-xl p-3 flex items-center gap-3 ${expired ? 'border-loss/40' : 'border-bdr'}`}>
                      {a.image
                        ? <img src={a.image} alt="" className="w-14 h-14 rounded-lg object-cover flex-shrink-0" />
                        : <div className="w-14 h-14 rounded-lg bg-darkBg grid place-items-center text-xl flex-shrink-0">📢</div>}
                      <div className="flex-1 min-w-0">
                        <p className="text-text text-sm font-bold truncate">{a.name}</p>
                        <p className={`text-[11px] mt-0.5 ${expired ? 'text-loss' : 'text-hint'}`}>
                          {a.expire_date ? `ينتهي ${a.expire_date}` : 'دائم'}{expired && ' · منتهٍ'}
                        </p>
                      </div>
                      <button onClick={() => { setEditing(a); window.scrollTo({ top: 0, behavior: 'smooth' }); }}
                        className="text-aqua text-xs font-bold border border-aqua/40 bg-aqua/10 rounded-lg px-3 py-1.5">تعديل</button>
                      <button onClick={async () => { if (confirm(`حذف الإعلان: «${a.name}»؟`)) { await apiDeleteAd(token!, a.id); load(); } }}
                        className="text-loss text-xs font-bold border border-loss/40 bg-loss/10 rounded-lg px-3 py-1.5">حذف</button>
                    </div>
                  );
                })}
                {items.length === 0 && <p className="text-hint text-sm text-center py-4">لا توجد إعلانات</p>}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

// Shared by create and edit, like NewsForm, so the two never drift apart.
function AdForm({ token, ad, onSaved, onCancel }: {
  token: string; ad?: AdminAd; onSaved: () => void; onCancel?: () => void;
}) {
  const blank = {
    name: '', image: '', link: '', start_date: '', expire_date: '', weight: '1',
    placement: 'interstitial', feed_position: '3', feed_repeat: '', format: 'banner',
    mobile_number: '', whatsapp_number: '',
    facebook_link: '', youtube_video: '', location: '', location_url: '',
  };
  const [f, setF] = useState(ad
    ? {
        name: ad.name ?? '', image: ad.image ?? '', link: ad.link ?? '',
        start_date: ad.start_date ?? '', expire_date: ad.expire_date ?? '',
        weight: String(ad.weight ?? 1),
        placement: ad.placement ?? 'interstitial',
        feed_position: String(ad.feed_position ?? 3),
        feed_repeat: ad.feed_repeat != null ? String(ad.feed_repeat) : '',
        format: ad.format ?? 'banner',
        mobile_number: ad.mobile_number ?? '', whatsapp_number: ad.whatsapp_number ?? '',
        facebook_link: ad.facebook_link ?? '', youtube_video: ad.youtube_video ?? '',
        location: ad.location ?? '', location_url: ad.location_url ?? '',
      }
    : blank);
  const [active, setActive] = useState<boolean>(ad?.active ?? true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string, v: string) => setF({ ...f, [k]: v });

  // WhatsApp link builder: local-only inputs that generate a ready wa.me URL and
  // drop it into the single "رابط الإعلان" field, so the admin never hand-writes
  // the wa.me/<number>?text=<message> format. Not persisted on their own — the
  // message rides along inside the link once inserted.
  const [waNum, setWaNum] = useState('');
  const [waMsg, setWaMsg] = useState('');
  const waBuilt = waAdLink(waNum, waMsg);
  const insertWa = () => { if (waBuilt) set('link', waBuilt); };

  const submit = async () => {
    setError(null); setBusy(true);
    try {
      if (ad) await apiUpdateAd(token, ad.id, { ...f, active });
      else { await apiCreateAd(token, { ...f, active }); setF(blank); setActive(true); }
      onSaved();
    } catch (e) { setError(e instanceof Error ? e.message : 'خطأ'); }
    finally { setBusy(false); }
  };

  return (
    <div className={`bg-gradient-to-b from-cardBg to-cardBg2 border rounded-2xl p-4 space-y-3 ${ad ? 'border-aqua/40' : 'border-bdr'}`}>
      <p className="text-aqua font-bold text-sm">{ad ? '✏️ تعديل الإعلان' : '➕ إعلان جديد'}</p>
      <Field label="اسم الإعلان *"><input value={f.name} onChange={e => set('name', e.target.value)} className={inputCls} /></Field>
      <Field label="الصورة (تظهر بملء الشاشة)"><SingleImage token={token} value={f.image} onChange={v => set('image', v)} /></Field>
      <Field label="🔗 رابط الإعلان (بالضغط على الصورة)"><input value={f.link} onChange={e => set('link', e.target.value)} dir="ltr" placeholder="https://… (موقع، فيسبوك، يوتيوب، أو رابط واتساب)" className={inputCls} /></Field>
      {/* WhatsApp builder: fills the link field above with a ready wa.me URL. */}
      <div className="rounded-xl border border-[#25D366]/30 bg-[#25D366]/5 p-2.5 space-y-2">
        <p className="text-[#25D366] text-[11px] font-bold">💬 عايز الضغط على الصورة يفتح واتساب؟ اكتب الرقم والرسالة واضغط «إدراج»</p>
        <div className="grid grid-cols-2 gap-2">
          <input value={waNum} onChange={e => setWaNum(e.target.value)} inputMode="tel" dir="ltr"
            placeholder="201012345678" className={inputCls} />
          <input value={waMsg} onChange={e => setWaMsg(e.target.value)} dir="rtl"
            placeholder="رسالة جاهزة (اختياري)" className={inputCls} />
        </div>
        <button type="button" onClick={insertWa} disabled={!waBuilt}
          className="w-full py-2 rounded-lg border border-[#25D366]/60 bg-[#25D366]/15 text-[#25D366] text-xs font-bold disabled:opacity-40">
          ↑ إدراج رابط واتساب في «رابط الإعلان»
        </button>
        <p className="text-hint text-[10px]">الرقم بصيغة دولية بدون «+» (مثال 201012345678). سيحلّ محل أي رابط موجود في الحقل أعلاه.</p>
      </div>
      <p className="text-hint text-[11px]">أزرار التواصل بالأسفل تظهر في إعلان ملء الشاشة فقط عند تعبئة حقلها.</p>
      <div className="grid grid-cols-2 gap-3">
        <Field label="📞 رقم الموبايل"><input value={f.mobile_number} onChange={e => set('mobile_number', e.target.value)} dir="ltr" className={inputCls} /></Field>
        <Field label="💬 واتساب (رقم دولي)"><input value={f.whatsapp_number} onChange={e => set('whatsapp_number', e.target.value)} dir="ltr" placeholder="201234567890" className={inputCls} /></Field>
        <Field label="📘 رابط فيسبوك"><input value={f.facebook_link} onChange={e => set('facebook_link', e.target.value)} dir="ltr" className={inputCls} /></Field>
        <Field label="▶ فيديو يوتيوب"><input value={f.youtube_video} onChange={e => set('youtube_video', e.target.value)} dir="ltr" className={inputCls} /></Field>
        <Field label="📍 اسم الموقع"><input value={f.location} onChange={e => set('location', e.target.value)} className={inputCls} /></Field>
        <Field label="🗺️ رابط الموقع (خريطة)"><input value={f.location_url} onChange={e => set('location_url', e.target.value)} dir="ltr" className={inputCls} /></Field>
      </div>
      <Field label="مكان الظهور">
        <div className="grid grid-cols-3 gap-2">
          {([
            ['interstitial', 'ملء الشاشة'],
            ['feed', 'في القائمة'],
            ['both', 'كلاهما'],
          ] as const).map(([val, label]) => (
            <button key={val} type="button" onClick={() => set('placement', val)}
              className={`py-2 rounded-lg border text-xs font-bold ${f.placement === val ? 'border-aqua/60 bg-aqua/10 text-aqua' : 'border-bdr text-hint'}`}>
              {label}
            </button>
          ))}
        </div>
      </Field>
      {(f.placement === 'feed' || f.placement === 'both') && (
        <div className="space-y-3">
          <Field label="شكل الإعلان في القائمة">
            <div className="grid grid-cols-2 gap-2">
              {([
                ['banner', 'بانر 2:1', 'عريض بعرض الشاشة'],
                ['square', 'مربّع (شريط)', 'صور 1:1 في شريط أفقي'],
              ] as const).map(([val, label, hint]) => (
                <button key={val} type="button" onClick={() => set('format', val)}
                  className={`py-2 px-2 rounded-lg border text-xs font-bold leading-tight ${f.format === val ? 'border-aqua/60 bg-aqua/10 text-aqua' : 'border-bdr text-hint'}`}>
                  {label}<br /><span className="text-[10px] font-normal opacity-80">{hint}</span>
                </button>
              ))}
            </div>
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label={f.format === 'square' ? 'موضع الشريط (بعد المباراة رقم N)' : 'موضع الإعلان (بعد المباراة رقم N)'}>
              <input type="number" min="1" value={f.feed_position}
                onChange={e => set('feed_position', e.target.value)} className={inputCls} />
            </Field>
            <Field label="تكرار كل (فارغ = بدون تكرار)">
              <input type="number" min="1" value={f.feed_repeat} placeholder="بدون تكرار"
                onChange={e => set('feed_repeat', e.target.value)} className={inputCls} />
            </Field>
            <p className="col-span-2 text-hint text-[11px]">
              يظهر بعد هذا العدد من المباريات بدءًا من المباراة التي تفتح عليها الصفحة (الأقرب للوقت الحالي، وتُحسب هي رقم 1). مثال: موضع 3 وتكرار 6 = بعد المباراة 3 ثم 9 ثم 15…
              {f.format === 'square' ? (
                <><br />استخدم صورة مربّعة 1:1 (مثال 1000×1000). كل الإعلانات المربّعة تظهر معًا في شريط أفقي واحد، والأعلى وزنًا يظهر أولًا، ويتحكّم موضعه في مكان الشريط.</>
              ) : (
                <><br />استخدم صورة بنسبة 2:1 (مثال 1200×600) لأن بطاقة القائمة تعرض الصورة كاملة بدون عنوان.</>
              )}
            </p>
          </div>
        </div>
      )}
      <div className="grid grid-cols-2 gap-3">
        <Field label="تاريخ البدء (فارغ = الآن)"><input type="date" value={f.start_date} onChange={e => set('start_date', e.target.value)} className={inputCls} /></Field>
        <Field label="تاريخ الانتهاء (فارغ = دائم)"><input type="date" value={f.expire_date} onChange={e => set('expire_date', e.target.value)} className={inputCls} /></Field>
        <Field label="الوزن (الأعلى يظهر أكثر)"><input type="number" min="1" value={f.weight} onChange={e => set('weight', e.target.value)} className={inputCls} /></Field>
        <Field label="الحالة">
          <button type="button" onClick={() => setActive(!active)}
            className={`w-full py-2 rounded-lg border text-sm font-bold ${active ? 'border-win/50 bg-win/10 text-win' : 'border-bdr text-hint'}`}>
            {active ? '✅ مُفعّل' : '⛔ معطّل'}
          </button>
        </Field>
      </div>
      {error && <p className="text-loss text-xs">{error}</p>}
      <div className="flex gap-2">
        <button onClick={submit} disabled={busy || !f.name.trim()}
          className="flex-1 bg-aqua text-on-accent font-extrabold py-2.5 rounded-xl disabled:opacity-50">
          {busy ? 'جارٍ الحفظ…' : ad ? 'حفظ التعديل' : 'إضافة الإعلان'}
        </button>
        {onCancel && <button onClick={onCancel} disabled={busy} className="flex-1 text-hint border border-bdr rounded-xl text-xs font-bold py-2.5">إلغاء</button>}
      </div>
    </div>
  );
}
