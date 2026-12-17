'use client';
/**
 * Crop-before-upload, like setting a profile picture on Facebook or WhatsApp:
 * the picked photo is shown behind a frame (a circle for people, a square for
 * logos), the user drags it into place and zooms, and only the framed part is
 * uploaded as a square image.
 *
 *   const file = await cropImage(picked, 'circle');   // null = cancelled
 *
 * Opened imperatively (its own React root on <body>) so every upload spot can
 * use it with a one-line change, whatever form state it keeps. The language
 * comes from <html lang>, which AppContext keeps in sync.
 *
 * Same component as web/src/components/ui/cropImage.tsx (youthscores).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';

export type CropShape = 'circle' | 'square';

const OUT = 800;   // output side, px — the server shrinks larger uploads anyway
const PAD = 28;    // visible margin around the frame, so the user sees what is cut
const MAX_ZOOM = 5; // × the "fills the frame" scale

export function cropImage(file: File, shape: CropShape): Promise<File | null> {
  // Anything the browser can't treat as an image goes up unchanged, and the
  // server's own checks decide (it rejects what it can't use).
  if (typeof window === 'undefined' || !file.type.startsWith('image/') || file.type === 'image/gif') {
    return Promise.resolve(file);
  }
  return new Promise(resolve => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    const root = createRoot(host);
    const finish = (out: File | null) => {
      resolve(out);
      // Unmount after the click handler that called us has returned.
      setTimeout(() => { root.unmount(); host.remove(); }, 0);
    };
    root.render(<CropDialog file={file} shape={shape} onDone={finish} />);
  });
}

/** For an <input type="file"> onChange: the picked file after cropping, or
 *  null when nothing was picked or the crop was cancelled (the input is then
 *  cleared, so it doesn't show a file that won't be sent). */
export async function cropPicked(input: HTMLInputElement, shape: CropShape): Promise<File | null> {
  const picked = input.files?.[0];
  if (!picked) return null;
  const out = await cropImage(picked, shape);
  if (!out) input.value = '';
  return out;
}

type View = { scale: number; x: number; y: number }; // image top-left, relative to the frame

/** Keep the frame covered: when the image is bigger than the frame it can't be
 *  dragged past an edge; when smaller (a zoomed-out logo) it stays inside. */
function clamp(v: View, w: number, h: number, frame: number): View {
  const dw = w * v.scale, dh = h * v.scale;
  const fit = (pos: number, size: number) =>
    size >= frame ? Math.min(0, Math.max(frame - size, pos)) : Math.max(0, Math.min(frame - size, pos));
  return { scale: v.scale, x: fit(v.x, dw), y: fit(v.y, dh) };
}

function CropDialog({ file, shape, onDone }: { file: File; shape: CropShape; onDone: (f: File | null) => void }) {
  const ar = (document.documentElement.lang || 'ar') !== 'en';
  const t = (a: string, e: string) => (ar ? a : e);

  const [src] = useState(() => URL.createObjectURL(file));
  const imgRef = useRef<HTMLImageElement | null>(null);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const [frame] = useState(() => Math.max(200, Math.min(340, window.innerWidth - 32 - 2 * PAD)));
  const [view, setView] = useState<View>({ scale: 1, x: 0, y: 0 });
  const [saving, setSaving] = useState(false);

  useEffect(() => () => URL.revokeObjectURL(src), [src]);

  // Scale limits: a person's photo must fill the circle; a logo may shrink
  // until it fits whole, so a wide logo needn't lose its ends.
  const cover = size ? Math.max(frame / size.w, frame / size.h) : 1;
  const contain = size ? Math.min(frame / size.w, frame / size.h) : 1;
  const minScale = shape === 'circle' ? cover : contain;
  const maxScale = cover * MAX_ZOOM;

  const onLoad = () => {
    const img = imgRef.current;
    if (!img || !img.naturalWidth) return;
    const w = img.naturalWidth, h = img.naturalHeight;
    const s = shape === 'circle' ? Math.max(frame / w, frame / h) : Math.min(frame / w, frame / h);
    setSize({ w, h });
    setView({ scale: s, x: (frame - w * s) / 2, y: (frame - h * s) / 2 });
  };

  /** Zoom to `next`, keeping the image point under (cx, cy) in place. */
  const zoomTo = useCallback((next: number, cx = frame / 2, cy = frame / 2) => {
    if (!size) return;
    setView(v => {
      const s = Math.min(maxScale, Math.max(minScale, next));
      const k = s / v.scale;
      return clamp({ scale: s, x: cx - (cx - v.x) * k, y: cy - (cy - v.y) * k }, size.w, size.h, frame);
    });
  }, [size, frame, minScale, maxScale]);

  const moveBy = useCallback((dx: number, dy: number) => {
    if (!size) return;
    setView(v => clamp({ ...v, x: v.x + dx, y: v.y + dy }, size.w, size.h, frame));
  }, [size, frame]);

  // Drag with one finger/mouse, pinch with two.
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const pinch = useRef<{ dist: number; scale: number } | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);

  const onPointerDown = (e: React.PointerEvent) => {
    (e.target as Element).setPointerCapture?.(e.pointerId);
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      pinch.current = { dist: Math.hypot(a.x - b.x, a.y - b.y), scale: view.scale };
    }
  };
  const onPointerMove = (e: React.PointerEvent) => {
    const prev = pointers.current.get(e.pointerId);
    if (!prev) return;
    const cur = { x: e.clientX, y: e.clientY };
    pointers.current.set(e.pointerId, cur);
    if (pointers.current.size === 1) {
      moveBy(cur.x - prev.x, cur.y - prev.y);
    } else if (pointers.current.size === 2 && pinch.current) {
      const [a, b] = [...pointers.current.values()];
      const rect = stageRef.current?.getBoundingClientRect();
      const cx = (a.x + b.x) / 2 - (rect?.left ?? 0) - PAD;
      const cy = (a.y + b.y) / 2 - (rect?.top ?? 0) - PAD;
      zoomTo(pinch.current.scale * Math.hypot(a.x - b.x, a.y - b.y) / pinch.current.dist, cx, cy);
    }
  };
  const onPointerUp = (e: React.PointerEvent) => {
    pointers.current.delete(e.pointerId);
    if (pointers.current.size < 2) pinch.current = null;
  };

  // Wheel zoom; a native listener because React's onWheel is passive.
  useEffect(() => {
    const el = stageRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      zoomTo(view.scale * Math.exp(-e.deltaY / 400), e.clientX - rect.left - PAD, e.clientY - rect.top - PAD);
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [zoomTo, view.scale]);

  // Keyboard: arrows move, +/- zoom, Esc cancels.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const step = e.shiftKey ? 30 : 8;
      if (e.key === 'Escape') onDone(null);
      else if (e.key === 'ArrowLeft') moveBy(-step, 0);
      else if (e.key === 'ArrowRight') moveBy(step, 0);
      else if (e.key === 'ArrowUp') moveBy(0, -step);
      else if (e.key === 'ArrowDown') moveBy(0, step);
      else if (e.key === '+' || e.key === '=') zoomTo(view.scale * 1.1);
      else if (e.key === '-') zoomTo(view.scale / 1.1);
      else return;
      e.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [moveBy, zoomTo, view.scale, onDone]);

  const save = async () => {
    const img = imgRef.current;
    if (!img || !size) return;
    setSaving(true);
    try {
      // Keep transparency for PNG/WebP logos; everything else becomes JPEG on
      // white (also what fills the margin of a zoomed-out logo).
      const png = file.type === 'image/png' || file.type === 'image/webp';
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = OUT;
      const ctx = canvas.getContext('2d')!;
      if (!png) { ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, OUT, OUT); }
      ctx.imageSmoothingQuality = 'high';
      const k = OUT / frame;
      ctx.drawImage(img, view.x * k, view.y * k, size.w * view.scale * k, size.h * view.scale * k);
      const type = png ? 'image/png' : 'image/jpeg';
      const blob = await new Promise<Blob | null>(r => canvas.toBlob(r, type, 0.9));
      if (!blob) { onDone(file); return; }
      const base = (file.name.replace(/\.[^.]+$/, '') || 'photo');
      onDone(new File([blob], `${base}.${png ? 'png' : 'jpg'}`, { type }));
    } catch {
      onDone(file); // a canvas failure must not lose the user's photo
    }
  };

  const stage = frame + 2 * PAD;
  // Zoom slider on a log scale, so each step feels the same size.
  const sliderMax = 100;
  const toSlider = (s: number) => (maxScale > minScale ? Math.round(Math.log(s / minScale) / Math.log(maxScale / minScale) * sliderMax) : 0);
  const fromSlider = (n: number) => minScale * Math.pow(maxScale / minScale, n / sliderMax);

  return (
    <div className="fixed inset-0 z-[1000] bg-black/70 flex items-center justify-center p-4" dir={ar ? 'rtl' : 'ltr'}
      role="dialog" aria-modal="true" aria-label={t('ضبط الصورة', 'Adjust photo')}>
      <div className="bg-cardBg border border-bdr rounded-2xl p-4 space-y-3 max-w-full">
        <div>
          <h2 className="text-text font-extrabold text-base">{t('ضبط الصورة', 'Adjust photo')}</h2>
          <p className="text-hint text-xs mt-0.5">
            {t('اسحب الصورة لتحريكها وكبّر أو صغّر، ثم احفظ. سيظهر ما داخل الإطار فقط.',
               'Drag to move and zoom in or out, then save. Only what is inside the frame is kept.')}
          </p>
        </div>

        <div ref={stageRef} dir="ltr"
          className="relative overflow-hidden rounded-xl bg-darkBg mx-auto select-none cursor-grab active:cursor-grabbing"
          style={{ width: stage, height: stage, touchAction: 'none' }}
          onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={onPointerUp}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img ref={imgRef} src={src} alt="" draggable={false} onLoad={onLoad}
            onError={() => onDone(file)}
            className="absolute max-w-none pointer-events-none"
            style={size ? { left: PAD + view.x, top: PAD + view.y, width: size.w * view.scale, height: size.h * view.scale }
                        : { opacity: 0 }} />
          {/* The frame: everything outside it is dimmed. */}
          <div className={`absolute pointer-events-none border-2 border-white/90 ${shape === 'circle' ? 'rounded-full' : 'rounded-md'}`}
            style={{ left: PAD, top: PAD, width: frame, height: frame, boxShadow: '0 0 0 9999px rgba(0,0,0,0.55)' }} />
        </div>

        <div className="flex items-center gap-2" dir="ltr">
          <button type="button" onClick={() => zoomTo(view.scale / 1.2)} aria-label={t('تصغير', 'Zoom out')}
            className="w-8 h-8 rounded-lg border border-bdr text-text font-bold">−</button>
          <input type="range" min={0} max={sliderMax} value={toSlider(view.scale)} disabled={!size}
            onChange={e => zoomTo(fromSlider(Number(e.target.value)))}
            aria-label={t('التكبير', 'Zoom')} className="flex-1 accent-aqua" />
          <button type="button" onClick={() => zoomTo(view.scale * 1.2)} aria-label={t('تكبير', 'Zoom in')}
            className="w-8 h-8 rounded-lg border border-bdr text-text font-bold">+</button>
        </div>

        <div className="flex gap-2">
          <button type="button" onClick={save} disabled={!size || saving}
            className="flex-1 bg-aqua text-on-accent font-extrabold py-2.5 rounded-xl disabled:opacity-50">
            {saving ? '…' : t('حفظ', 'Save')}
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
