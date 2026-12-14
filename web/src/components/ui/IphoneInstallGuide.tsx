'use client';
import { useEffect, useState, type ReactNode } from 'react';

/**
 * iPhone install: Youth Scores has no App Store app, but the site is an
 * installable PWA, so on iPhone it's added from Safari to the home screen.
 * Renders an "iPhone" button that opens a popup with the three Safari steps.
 * (Android users get the Google Play app; see the contact page.)
 */

const svg = (children: ReactNode, filled = false, size = 22) => (
  <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden
    fill={filled ? 'currentColor' : 'none'} stroke={filled ? 'none' : 'currentColor'}
    strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    {children}
  </svg>
);
export const AppleIcon = ({ size = 22 }: { size?: number }) => svg(<g transform="translate(12 12) scale(1.3) translate(-12 -12.4)">
  <path d="M15.6 12.6c0-1.6 1.3-2.4 1.4-2.5-.8-1.1-2-1.3-2.4-1.3-1-.1-2 .6-2.5.6s-1.3-.6-2.2-.6C8.7 8.8 7.6 9.5 7 10.6c-1.3 2.2-.3 5.5.9 7.3.6.9 1.3 1.9 2.2 1.8.9 0 1.2-.6 2.3-.6s1.4.6 2.3.6c1 0 1.6-.9 2.1-1.8.7-1 .9-1.9 1-2-.1 0-1.9-.7-2-2.9z" />
  <path d="M13.9 7.4c.5-.6.8-1.4.7-2.2-.7 0-1.6.5-2.1 1.1-.5.5-.9 1.3-.8 2.1.8.1 1.6-.4 2.2-1z" />
</g>, true, size);
const ShareIcon = () => svg(<>
  <path d="M12 3v12" /><path d="m8 7 4-4 4 4" />
  <path d="M8 10H6a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-9a1 1 0 0 0-1-1h-2" />
</>);
const PlusSquareIcon = () => svg(<>
  <rect x="4" y="4" width="16" height="16" rx="2" /><path d="M12 8v8M8 12h8" />
</>);

function IphonePopup({ isAr, onClose }: { isAr: boolean; onClose: () => void }) {
  const t = (ar: string, en: string) => (isAr ? ar : en);

  // Escape closes; the page behind doesn't scroll while it's open.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { window.removeEventListener('keydown', onKey); document.body.style.overflow = prev; };
  }, [onClose]);

  const steps: { icon: ReactNode; text: string }[] = [
    { icon: <ShareIcon />, text: t('افتح youthscores.org في Safari واضغط زر المشاركة', 'Open youthscores.org in Safari and tap the Share button') },
    { icon: <PlusSquareIcon />, text: t('مرّر واختر «إضافة إلى الشاشة الرئيسية»', 'Scroll and choose "Add to Home Screen"') },
    { icon: <AppleIcon />, text: t('اضغط «إضافة» وستظهر أيقونة Youth Scores على شاشتك', 'Tap "Add" and the Youth Scores icon appears on your screen') },
  ];

  return (
    <div className="fixed inset-0 z-[60] bg-black/60 flex items-end sm:items-center justify-center p-3" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-labelledby="iphone-install-title"
        className="relative w-full max-w-sm bg-cardBg border border-bdr rounded-2xl p-5 shadow-2xl text-start"
        onClick={e => e.stopPropagation()}>
        <button onClick={onClose} aria-label={t('إغلاق', 'Close')}
          className="absolute top-3 end-3 w-8 h-8 grid place-items-center rounded-full text-hint hover:text-text hover:bg-darkBg transition-colors">
          ✕
        </button>
        <h2 id="iphone-install-title" className="text-text font-black text-base pe-8 mb-1">
          {t('ثبّت Youth Scores على الآيفون', 'Install Youth Scores on iPhone')}
        </h2>
        <p className="text-hint text-xs mb-4 leading-relaxed">
          {t('من متصفح Safari، بدون تحميل من المتجر:', 'From Safari, no App Store download needed:')}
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
          {t('حسنًا', 'Got it')}
        </button>
      </div>
    </div>
  );
}

/** "iPhone" button (styled like the Google Play button) + its instructions popup. */
export default function IphoneInstallButton({ isAr }: { isAr: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}
        className="inline-flex items-center gap-2 bg-darkBg border border-aqua/30 text-text text-sm font-bold px-5 py-3 rounded-xl hover:border-aqua/60 transition-colors">
        <span className="text-aqua"><AppleIcon size={18} /></span>
        {isAr ? 'آيفون' : 'iPhone'}
      </button>
      {open && <IphonePopup isAr={isAr} onClose={() => setOpen(false)} />}
    </>
  );
}
