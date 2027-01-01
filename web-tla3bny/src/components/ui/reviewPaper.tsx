'use client';
/**
 * Preview a paper photo before it is uploaded, with buttons to turn it left or
 * right. Phones often save a photographed certificate sideways or upside down,
 * and the organizer then has to read it that way, so the coach straightens it
 * here first:
 *
 *   const file = await reviewPaper(picked);   // null = cancelled
 *
 * PDFs and anything the browser can't show go up unchanged, with no dialog.
 * Opened imperatively (its own React root on <body>), like cropImage; the
 * language comes from <html lang>, which AppContext keeps in sync.
 */
import { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';

// Longest side of a rotated result: the server keeps no more than this anyway.
const MAX_SIDE = 1920;

export function reviewPaper(file: File): Promise<File | null> {
  if (typeof window === 'undefined' || !file.type.startsWith('image/') || file.type === 'image/gif') {
    return Promise.resolve(file);
  }
  return new Promise(resolve => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    const root = createRoot(host);
    const finish = (out: File | null) => {
      resolve(out);
      setTimeout(() => { root.unmount(); host.remove(); }, 0);
    };
    root.render(<PaperDialog file={file} onDone={finish} />);
  });
}

/** For an <input type="file"> onChange: the picked paper after review, or null
 *  when nothing was picked or it was cancelled (the input is then cleared). */
export async function reviewPicked(input: HTMLInputElement): Promise<File | null> {
  const picked = input.files?.[0];
  if (!picked) return null;
  const out = await reviewPaper(picked);
  if (!out) input.value = '';
  return out;
}

/** Draw `img` turned by `quarter` × 90° clockwise into a JPEG. */
async function rotated(img: HTMLImageElement, quarter: number, file: File): Promise<File> {
  const w = img.naturalWidth, h = img.naturalHeight;
  const k = Math.min(1, MAX_SIDE / Math.max(w, h));
  const sw = Math.round(w * k), sh = Math.round(h * k);
  const side = quarter % 2 === 1;
  const canvas = document.createElement('canvas');
  canvas.width = side ? sh : sw;
  canvas.height = side ? sw : sh;
  const ctx = canvas.getContext('2d');
  if (!ctx) return file;
  ctx.fillStyle = '#fff';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.imageSmoothingQuality = 'high';
  ctx.translate(canvas.width / 2, canvas.height / 2);
  ctx.rotate(quarter * Math.PI / 2);
  ctx.drawImage(img, -sw / 2, -sh / 2, sw, sh);
  const blob = await new Promise<Blob | null>(r => canvas.toBlob(r, 'image/jpeg', 0.85));
  if (!blob) return file;
  const base = file.name.replace(/\.[^.]+$/, '') || 'paper';
  return new File([blob], `${base}.jpg`, { type: 'image/jpeg' });
}

function PaperDialog({ file, onDone }: { file: File; onDone: (f: File | null) => void }) {
  const ar = (document.documentElement.lang || 'ar') !== 'en';
  const t = (a: string, e: string) => (ar ? a : e);

  const [src] = useState(() => URL.createObjectURL(file));
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  const [quarter, setQuarter] = useState(0); // clockwise quarter turns, 0–3
  const [saving, setSaving] = useState(false);

  useEffect(() => () => URL.revokeObjectURL(src), [src]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onDone(null); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onDone]);

  const turn = (by: 1 | -1) => setQuarter(q => (q + by + 4) % 4);

  // Fit the turned image inside the box: when it lies on its side its width
  // and height swap places.
  const boxW = Math.min(360, window.innerWidth - 64);
  const boxH = Math.round(window.innerHeight * 0.55);
  let dispW = 0, dispH = 0;
  if (img) {
    const side = quarter % 2 === 1;
    const w = side ? img.naturalHeight : img.naturalWidth;
    const h = side ? img.naturalWidth : img.naturalHeight;
    const s = Math.min(boxW / w, boxH / h);
    dispW = img.naturalWidth * s;
    dispH = img.naturalHeight * s;
  }

  const save = async () => {
    if (!img) return;
    if (quarter === 0) { onDone(file); return; } // untouched: the upload shrinks it
    setSaving(true);
    try { onDone(await rotated(img, quarter, file)); }
    catch { onDone(file); } // a canvas failure must not lose the paper
  };

  const btn = 'inline-flex items-center justify-center gap-1.5 h-10 px-3 rounded-lg border border-bdr text-text text-sm font-bold hover:border-aqua hover:text-aqua disabled:opacity-40';

  return (
    <div className="fixed inset-0 z-[1000] bg-black/70 flex items-center justify-center p-4" dir={ar ? 'rtl' : 'ltr'}
      role="dialog" aria-modal="true" aria-label={t('مراجعة الورقة', 'Check the paper')}>
      <div className="bg-cardBg border border-bdr rounded-2xl p-4 space-y-3 max-w-full">
        <div>
          <h2 className="text-text font-extrabold text-base">{t('مراجعة الورقة', 'Check the paper')}</h2>
          <p className="text-hint text-xs mt-0.5">
            {t('لو الصورة مقلوبة أو بالعرض، لفّها حتى تُقرأ بشكل صحيح ثم اضغط تأكيد.',
               'If the photo is sideways or upside down, turn it until it reads correctly, then confirm.')}
          </p>
        </div>

        <div className="rounded-xl bg-darkBg mx-auto flex items-center justify-center overflow-hidden"
          style={{ width: boxW, height: boxH }}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={src} alt="" draggable={false}
            onLoad={e => setImg(e.currentTarget)}
            onError={() => onDone(file)}
            className="max-w-none select-none transition-transform duration-200"
            style={img ? { width: dispW, height: dispH, transform: `rotate(${quarter * 90}deg)` } : { opacity: 0 }} />
        </div>

        <div className="flex items-center justify-center gap-2" dir="ltr">
          <button type="button" onClick={() => turn(-1)} disabled={!img || saving} className={btn}
            aria-label={t('تدوير لليسار', 'Rotate left')}>↺ {t('يسار', 'Left')}</button>
          <button type="button" onClick={() => turn(1)} disabled={!img || saving} className={btn}
            aria-label={t('تدوير لليمين', 'Rotate right')}>{t('يمين', 'Right')} ↻</button>
        </div>

        <div className="flex gap-2">
          <button type="button" onClick={save} disabled={!img || saving}
            className="flex-1 bg-aqua text-on-accent font-extrabold py-2.5 rounded-xl disabled:opacity-50">
            {saving ? '…' : t('تأكيد', 'Confirm')}
          </button>
          <button type="button" onClick={() => onDone(null)} disabled={saving}
            className="flex-1 text-hint border border-bdr rounded-xl text-sm font-bold py-2.5">
            {t('إلغاء', 'Cancel')}
          </button>
        </div>
      </div>
    </div>
  );
}
