'use client';
import { useState, useEffect, useMemo } from 'react';
import Link from 'next/link';
import { useApp } from '@/context/AppContext';
import AppBar from '@/components/ui/AppBar';
import Spinner from '@/components/ui/Spinner';
import { hrefFor } from '@/lib/links';
import { localize, safeUrl } from '@/lib/utils';

// Spelling-folded search so "الاميريه" finds "الأميرية".
const fold = (s: string) => s
  .replace(/[ً-ْٰـ]/g, '')
  .replace(/[أإآٱ]/g, 'ا').replace(/ة/g, 'ه').replace(/ى/g, 'ي')
  .toLowerCase().trim();

export default function VenuesPage() {
  const { config, configLoading, locale, markVenuesSeen } = useApp();
  const [q, setQ] = useState('');
  const isAr = locale === 'ar';

  // Opening the Venues page clears its bottom-bar badge (and keeps it cleared
  // while viewing, even across a background feed refresh).
  useEffect(() => { markVenuesSeen(); }, [markVenuesSeen]);

  // Busiest grounds first (when the backend sends counts), then by name.
  const venues = useMemo(() => {
    const nq = fold(q);
    return (config?.venues ?? [])
      .filter(v => !nq || fold(localize(v.name, locale)).includes(nq))
      .sort((a, b) => (b.matches ?? 0) - (a.matches ?? 0)
        || localize(a.name, locale).localeCompare(localize(b.name, locale), 'ar'));
  }, [config?.venues, q, locale]);

  return (
    <>
      <AppBar title={isAr ? 'الملاعب' : 'Venues'} />

      <div className="p-3">
        <input value={q} onChange={e => setQ(e.target.value)} placeholder={isAr ? 'بحث...' : 'Search...'}
          className="w-full bg-cardBg border border-bdr rounded-xl px-4 py-2.5 text-text text-sm placeholder-hint outline-none focus:border-aqua mb-3" />

        {configLoading && !config && <Spinner />}

        <div className="space-y-2">
          {venues.map(v => (
            <div key={v.venue_id} className="bg-gradient-to-b from-cardBg to-cardBg2 border border-bdr rounded-xl flex items-center gap-3 px-4 py-3 transition-all hover:border-aqua/30">
              <Link href={hrefFor('venue', v.venue_id)} className="flex-1 min-w-0 flex items-center gap-3">
                <span className="w-10 h-10 rounded-xl grid place-items-center text-lg bg-aqua/10 border border-aqua/20 flex-shrink-0">🏟️</span>
                <span className="min-w-0">
                  <span className="block text-text text-sm font-medium truncate">{localize(v.name, locale)}</span>
                  {!!v.matches && (
                    <span className="block text-hint text-[11px] tnum">
                      {isAr ? `${v.matches} مباراة` : `${v.matches} matches`}
                    </span>
                  )}
                </span>
              </Link>
              {safeUrl(v.url) && (
                <a href={safeUrl(v.url)} target="_blank" rel="noopener noreferrer"
                  className="flex items-center gap-1.5 text-aqua text-xs font-bold bg-aqua/10 border border-aqua/30 rounded-lg px-3 py-1.5 hover:bg-aqua/20 transition-colors">
                  📍 {isAr ? 'الخريطة' : 'Map'}
                </a>
              )}
              {safeUrl(v.whatsapp_url) && (
                <a href={safeUrl(v.whatsapp_url)} target="_blank" rel="noopener noreferrer"
                  className="flex items-center gap-1.5 text-[#25D366] text-xs font-bold bg-[#25D366]/10 border border-[#25D366]/30 rounded-lg px-3 py-1.5 hover:bg-[#25D366]/20 transition-colors">
                  💬 {isAr ? 'حجز' : 'Book'}
                </a>
              )}
            </div>
          ))}
          {!configLoading && venues.length === 0 && (
            <p className="text-center text-hint py-12">{isAr ? 'لا توجد ملاعب' : 'No venues'}</p>
          )}
        </div>
      </div>
    </>
  );
}
