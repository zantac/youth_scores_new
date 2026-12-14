'use client';
import { useEffect, useState, type ReactNode } from 'react';
import { useTT } from './kit';

/**
 * "Install tla3bny on your phone": an iPhone and an Android button, each
 * opening a popup with the three steps to add the site to the home screen.
 * tla3bny has no store app on either platform; the site is a PWA (see
 * public/manifest.json), so installing it from the browser is the app.
 */

type Platform = 'ios' | 'android';

// ── Icons (inline, currentColor) ─────────────────────────────────────────────
const svg = (children: ReactNode, filled = false) => (
  <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden
    fill={filled ? 'currentColor' : 'none'} stroke={filled ? 'none' : 'currentColor'}
    strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    {children}
  </svg>
);
const AppleIcon = () => svg(<g transform="translate(12 12) scale(1.3) translate(-12 -12.4)">
  <path d="M15.6 12.6c0-1.6 1.3-2.4 1.4-2.5-.8-1.1-2-1.3-2.4-1.3-1-.1-2 .6-2.5.6s-1.3-.6-2.2-.6C8.7 8.8 7.6 9.5 7 10.6c-1.3 2.2-.3 5.5.9 7.3.6.9 1.3 1.9 2.2 1.8.9 0 1.2-.6 2.3-.6s1.4.6 2.3.6c1 0 1.6-.9 2.1-1.8.7-1 .9-1.9 1-2-.1 0-1.9-.7-2-2.9z" />
  <path d="M13.9 7.4c.5-.6.8-1.4.7-2.2-.7 0-1.6.5-2.1 1.1-.5.5-.9 1.3-.8 2.1.8.1 1.6-.4 2.2-1z" />
</g>, true);
const AndroidIcon = () => svg(<g transform="translate(12 12) scale(1.45) translate(-12 -11.2)">
  <path d="M5.5 15a6.5 6.5 0 0 1 13 0z" />
  <path d="M7.6 9.6 6.2 7.4M16.4 9.6l1.4-2.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
  <circle cx="9.5" cy="12.6" r=".9" fill="rgb(var(--surface-rgb))" />
  <circle cx="14.5" cy="12.6" r=".9" fill="rgb(var(--surface-rgb))" />
</g>, true);
const ShareIcon = () => svg(<>
  <path d="M12 3v12" /><path d="m8 7 4-4 4 4" />
  <path d="M8 10H6a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-9a1 1 0 0 0-1-1h-2" />
</>);
const PlusSquareIcon = () => svg(<>
  <rect x="4" y="4" width="16" height="16" rx="2" /><path d="M12 8v8M8 12h8" />
</>);
const DotsIcon = () => svg(<>
  <circle cx="12" cy="5" r="1.8" /><circle cx="12" cy="12" r="1.8" /><circle cx="12" cy="19" r="1.8" />
</>, true);

// ── Popup ────────────────────────────────────────────────────────────────────
function InstallPopup({ platform, onClose }: { platform: Platform; onClose: () => void }) {
  const tt = useTT();
  const ios = platform === 'ios';

  // Escape closes; the page behind doesn't scroll while it's open.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { window.removeEventListener('keydown', onKey); document.body.style.overflow = prev; };
  }, [onClose]);

  const steps: { icon: ReactNode; text: string }[] = ios
    ? [
        { icon: <ShareIcon />, text: tt('اضغط زر المشاركة في شريط Safari', 'Tap the Share button in Safari\'s bar') },
        { icon: <PlusSquareIcon />, text: tt('مرّر واختر «إضافة إلى الشاشة الرئيسية»', 'Scroll and choose "Add to Home Screen"') },
        { icon: <AppleIcon />, text: tt('اضغط «إضافة» وستظهر أيقونة تلاعبني على شاشتك', 'Tap "Add" and the Tla3bny icon appears on your screen') },
      ]
    : [
        { icon: <DotsIcon />, text: tt('اضغط ⋮ أعلى متصفح Chrome', 'Tap ⋮ at the top of Chrome') },
        { icon: <PlusSquareIcon />, text: tt('اختر «تثبيت التطبيق» أو «إضافة إلى الشاشة الرئيسية»', 'Choose "Install app" or "Add to Home screen"') },
        { icon: <AndroidIcon />, text: tt('اضغط «تثبيت»', 'Tap "Install"') },
      ];

  return (
    <div className="fixed inset-0 z-[60] bg-black/60 flex items-end sm:items-center justify-center p-3" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-labelledby="install-title"
        className="relative w-full max-w-sm bg-cardBg border border-bdr rounded-2xl p-5 shadow-2xl"
        onClick={e => e.stopPropagation()}>
        <button onClick={onClose} aria-label={tt('إغلاق', 'Close')}
          className="absolute top-3 end-3 w-8 h-8 grid place-items-center rounded-full text-hint hover:text-text hover:bg-darkBg transition-colors">
          ✕
        </button>
        <h2 id="install-title" className="text-text font-black text-base pe-8 mb-1">
          {ios ? tt('ثبّت تلاعبني على الآيفون', 'Install Tla3bny on iPhone') : tt('ثبّت تلاعبني على أندرويد', 'Install Tla3bny on Android')}
        </h2>
        <p className="text-hint text-xs mb-4 leading-relaxed">
          {ios
            ? tt('من متصفح Safari، بدون تحميل من المتجر:', 'From Safari, no store download needed:')
            : tt('تلاعبني غير متوفر على Google Play، ويُثبَّت مباشرة من متصفح Chrome:', 'Tla3bny isn\'t on Google Play; install it straight from Chrome:')}
        </p>
        <ol className="space-y-3">
          {steps.map((s, i) => (
            <li key={i} className="flex items-center gap-3">
              <span className="w-6 h-6 rounded-full bg-text text-cardBg text-xs font-black grid place-items-center flex-shrink-0 tnum">{i + 1}</span>
              <span className="w-10 h-10 rounded-xl bg-aqua/10 text-aqua grid place-items-center flex-shrink-0">{s.icon}</span>
              <span className="text-text text-sm leading-snug">{s.text}</span>
            </li>
          ))}
        </ol>
        <button onClick={onClose}
          className="mt-5 w-full bg-aqua text-on-accent font-bold text-sm py-2.5 rounded-xl active:opacity-80">
          {tt('حسنًا', 'Got it')}
        </button>
      </div>
    </div>
  );
}

// ── Section ──────────────────────────────────────────────────────────────────
export default function InstallGuide() {
  const tt = useTT();
  const [open, setOpen] = useState<Platform | null>(null);

  const button = (p: Platform, icon: ReactNode, label: string) => (
    <button onClick={() => setOpen(p)}
      className="flex-1 flex flex-col items-center gap-2 bg-darkBg border border-aqua/30 rounded-xl py-4 active:bg-aqua/10 hover:border-aqua/60 transition-colors">
      <span className="w-11 h-11 rounded-full bg-aqua/10 text-aqua grid place-items-center">{icon}</span>
      <span className="text-text text-sm font-bold">{label}</span>
    </button>
  );

  return (
    <section className="bg-cardBg border border-bdr rounded-2xl p-5 text-center space-y-3">
      <p className="text-text font-bold text-sm">{tt('📲 ثبّت تلاعبني على هاتفك', '📲 Install Tla3bny on your phone')}</p>
      <p className="text-teal text-xs">
        {tt('أضف الموقع لشاشتك الرئيسية ليفتح كتطبيق — اختر نوع هاتفك:', 'Add the site to your home screen so it opens like an app. Pick your phone:')}
      </p>
      <div className="flex gap-3">
        {button('ios', <AppleIcon />, tt('آيفون', 'iPhone'))}
        {button('android', <AndroidIcon />, tt('أندرويد', 'Android'))}
      </div>
      {open && <InstallPopup platform={open} onClose={() => setOpen(null)} />}
    </section>
  );
}
