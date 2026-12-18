'use client';
import { useState } from 'react';
import { mediaUrl, type TCompetition } from '@/lib/tla3bnyApi';
import { Card, PhotoLightbox, useTT } from './kit';

// The competition mascot (تميمة البطولة), animated. Mascot art usually comes on a
// black background (a JPEG has no transparency), so it always sits on a black
// stage: the picture's own background melts into it in both themes. The
// animations live in globals.css (mascot-*) and stop under reduced motion.

// Embers rising around the mascot on the big stage: [left %, delay s, size px].
const EMBERS: [number, number, number][] = [
  [18, 0, 5], [30, 1.1, 4], [44, 0.5, 6], [58, 1.7, 4], [70, 0.8, 5], [82, 2.1, 4],
];

/** Small mascot tile for the competition hero; tap to see it full screen. */
export function MascotBadge({ comp }: { comp: TCompetition }) {
  const tt = useTT();
  const [open, setOpen] = useState(false);
  const src = mediaUrl(comp.mascot_path);
  if (!src) return null;
  const alt = comp.mascot_name || tt('تميمة البطولة', 'Competition mascot');
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} title={alt} aria-label={alt}
        className="mascot-enter relative w-16 h-24 sm:w-20 sm:h-28 rounded-xl bg-black border border-bdr/60 overflow-hidden flex-shrink-0 cursor-zoom-in">
        <span aria-hidden="true" className="mascot-aura absolute inset-2 rounded-full"
          style={{ background: 'radial-gradient(circle, rgba(251,146,60,.45), rgba(56,189,248,.2) 50%, transparent 72%)' }} />
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={src} alt="" className="mascot-float relative w-full h-full object-contain p-1" />
      </button>
      {open && <PhotoLightbox src={src} alt={alt} onClose={() => setOpen(false)} />}
    </>
  );
}

/** The big mascot stage at the top of the competition's About tab. */
export function MascotStage({ comp }: { comp: TCompetition }) {
  const tt = useTT();
  const [open, setOpen] = useState(false);
  const src = mediaUrl(comp.mascot_path);
  if (!src) return null;
  const alt = comp.mascot_name || tt('تميمة البطولة', 'Competition mascot');
  return (
    <Card className="p-0 overflow-hidden">
      <div className="relative h-72 sm:h-80 bg-black overflow-hidden">
        {/* Spotlight behind the mascot */}
        <div aria-hidden="true" className="mascot-aura absolute left-1/2 top-1/2 w-64 h-64 -ml-32 -mt-32 rounded-full"
          style={{ background: 'radial-gradient(circle, rgba(251,146,60,.5), rgba(56,189,248,.22) 50%, transparent 72%)' }} />
        {/* Rising embers */}
        {EMBERS.map(([left, delay, size]) => (
          <span key={left} aria-hidden="true" className="mascot-ember absolute bottom-6 rounded-full bg-orange-400"
            style={{ left: `${left}%`, width: size, height: size, animationDelay: `${delay}s`, boxShadow: '0 0 8px rgba(251,146,60,.9)' }} />
        ))}
        {/* Shadow on the floor */}
        <div aria-hidden="true" className="mascot-shadow absolute bottom-3 left-1/2 -ml-16 w-32 h-3 rounded-full bg-white/15 blur-sm" />
        <button type="button" onClick={() => setOpen(true)} aria-label={alt}
          className="mascot-enter absolute inset-0 flex items-center justify-center py-5 cursor-zoom-in">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={src} alt={alt} className="mascot-float h-full w-auto max-w-full object-contain" />
        </button>
      </div>
      <div className="p-3 text-center">
        <p className="text-hint text-[11px] font-bold">{tt('تميمة البطولة', 'Competition mascot')}</p>
        {comp.mascot_name && <p className="text-text font-black text-lg">{comp.mascot_name}</p>}
      </div>
      {open && <PhotoLightbox src={src} alt={alt} onClose={() => setOpen(false)} />}
    </Card>
  );
}
