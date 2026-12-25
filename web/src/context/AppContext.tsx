'use client';
import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from 'react';
import { DEFAULT_AD_SETTINGS } from '@/lib/types';
import type { ConfigData, CompetitionData, AdItem } from '@/lib/types';
import { fetchConfig, fetchCompetition } from '@/lib/api';
import { initNotifications } from '@/lib/notifications';
import { adNotExpired } from '@/lib/utils';
import { countUnseen, markSeen } from '@/lib/seen';

// Stable per-item ids for the "new items" badges. News rows carry a DB id; fall
// back to date+title so an id-less row still tracks. Venues carry a venue_id.
const newsIds = (cfg: ConfigData): string[] =>
  (cfg.news ?? []).map(n =>
    n.id != null ? `n${n.id}` : `d${n.date}|${typeof n.title === 'string' ? n.title : n.title.ar}`);
const venueIds = (cfg: ConfigData): string[] =>
  (cfg.venues ?? []).map(v => String(v.venue_id));

interface AppContextValue {
  locale: 'ar' | 'en';
  isDark: boolean;
  toggleLocale: () => void;
  toggleTheme: () => void;
  config: ConfigData | null;
  configLoading: boolean;
  configError: string | null;
  competition: CompetitionData | null;
  compLoading: boolean;
  compError: string | null;
  compUrl: string | null;
  compTitle: string;
  loadCompetition: (url: string, title: string) => Promise<void>;
  refreshCompetition: () => Promise<void>;
  refreshCompetitionSilent: () => Promise<void>;
  refreshConfig: () => Promise<void>;
  refreshConfigSilent: () => Promise<void>;
  pendingAd: AdItem | null;
  clearAd: () => void;
  showInterstitial: (cfg?: ConfigData | null, compKey?: string) => void;
  newNewsCount: number;
  newVenuesCount: number;
  markNewsSeen: () => void;
  markVenuesSeen: () => void;
}

const Ctx = createContext<AppContextValue | null>(null);

export function useApp() {
  const c = useContext(Ctx);
  if (!c) throw new Error('useApp outside AppProvider');
  return c;
}

export function AppProvider({ children }: { children: React.ReactNode }) {
  const [locale, setLocale]       = useState<'ar' | 'en'>('ar');
  const [isDark, setIsDark]       = useState(true);
  const [config, setConfig]       = useState<ConfigData | null>(null);
  const [configLoading, setCfgL]  = useState(false);
  const [configError, setCfgErr]  = useState<string | null>(null);
  const [competition, setComp]    = useState<CompetitionData | null>(null);
  const [compLoading, setCompL]   = useState(false);
  const [compError, setCompErr]   = useState<string | null>(null);
  const [compUrl, setCompUrl]     = useState<string | null>(null);
  const [compTitle, setCompTitle] = useState('');
  const [pendingAd, setPendingAd] = useState<AdItem | null>(null);
  const [newNewsCount, setNewNewsCount]     = useState(0);
  const [newVenuesCount, setNewVenuesCount] = useState(0);
  const cache      = useRef(new Map<string, CompetitionData>());
  const shownAds   = useRef(new Set<number>());

  const clearAd = useCallback(() => setPendingAd(null), []);

  const pickAd = useCallback((cfg: ConfigData | null): AdItem | null => {
    if (!cfg?.ads?.length) return null;
    const now = new Date();
    // Interstitial pick only — feed-only ads render in the match feed instead.
    const valid = cfg.ads.filter(a =>
      adNotExpired(a.expire_date, now) &&
      (a.placement ?? 'interstitial') !== 'feed');
    if (!valid.length) return null;

    let pool = valid.filter(a => !shownAds.current.has(a.id));
    if (!pool.length) {
      shownAds.current.clear();
      pool = valid;
    }

    // Weighted random: a higher `weight` is shown proportionally more often.
    const w = (a: AdItem) => Math.max(1, a.weight ?? 1);
    let r = Math.random() * pool.reduce((s, a) => s + w(a), 0);
    const ad = pool.find(a => (r -= w(a)) < 0) ?? pool[pool.length - 1];
    shownAds.current.add(ad.id);
    return ad;
  }, []);

  // Live ref to config so showInterstitial stays stable (identity never changes on
  // a background config refresh). If it changed, the effect that fires it on a
  // competition open would re-run on every refresh and pop the ad repeatedly.
  const configRef = useRef<ConfigData | null>(config);
  useEffect(() => { configRef.current = config; }, [config]);

  // Show a fullscreen interstitial (if any eligible ad exists). Called once per
  // competition open by CompetitionView.
  //
  // The caller passes the config it just gated on. We can't rely on configRef
  // here: it's synced in the effect above, which lives in this provider (the
  // parent), and React flushes passive effects child-before-parent. On the commit
  // where config first arrives — the common case, since ads ride the big /api/data
  // blob that lands after the user has opened a competition — CompetitionView's
  // effect fires first, sees its fresh `config` prop, and calls this before the
  // ref has been updated. Reading configRef then would see the stale (null) value
  // and pickAd would find nothing.
  //
  // De-dupe per competition via sessionStorage, NOT a React ref: switching tabs on
  // the competition page triggers a full page reload (the static-export sentinel
  // route can't client-navigate a query-only change), which remounts the whole app
  // and wipes any in-memory guard — so the ad would re-pop on every tab. The key
  // (the competition's data url) survives the reload, so the same competition is
  // skipped until a *different* one is opened.
  const showInterstitial = useCallback((cfg: ConfigData | null = configRef.current, compKey?: string) => {
    if (compKey !== undefined) {
      try {
        if (sessionStorage.getItem('lastInterstitialComp') === compKey) return;
        sessionStorage.setItem('lastInterstitialComp', compKey);
      } catch { /* sessionStorage unavailable — fall through and show */ }
    }
    // The frequency cap from the server (same rule as the app): after one
    // interstitial, none for `interstitial_gap_minutes`. In localStorage so it
    // holds across the full-page reloads and other tabs.
    const gapMs = (cfg?.ad_settings ?? DEFAULT_AD_SETTINGS).interstitial_gap_minutes * 60_000;
    if (gapMs > 0) {
      try {
        const last = Number(localStorage.getItem('lastInterstitialAt') ?? 0);
        if (Date.now() - last < gapMs) return;
      } catch { /* storage unavailable — fall through and show */ }
    }
    const ad = pickAd(cfg);
    if (!ad) return;
    try { localStorage.setItem('lastInterstitialAt', String(Date.now())); } catch { /* best effort */ }
    setPendingAd(ad);
  }, [pickAd]);

  // Persist preferences
  useEffect(() => {
    const l = localStorage.getItem('locale') as 'ar' | 'en' | null;
    const d = localStorage.getItem('isDark');
    if (l) setLocale(l);
    if (d !== null) setIsDark(d === 'true');
  }, []);

  // Keep <html> lang/dir/theme in sync with state. The pre-paint inline script
  // in the root layout already applied the saved prefs before hydration, so skip
  // the first run here — it still carries the 'ar'/dark defaults from the initial
  // state and would clobber the script's correction before the effect above loads
  // the saved prefs. Every later change (saved prefs loading in, a user toggle)
  // runs normally.
  const htmlSynced = useRef(false);
  useEffect(() => {
    if (!htmlSynced.current) { htmlSynced.current = true; return; }
    document.documentElement.setAttribute('dir', locale === 'ar' ? 'rtl' : 'ltr');
    document.documentElement.setAttribute('lang', locale);
    document.documentElement.classList.toggle('dark', isDark);
  }, [locale, isDark]);

  const toggleLocale = useCallback(() => {
    setLocale(l => { const n = l === 'ar' ? 'en' : 'ar'; localStorage.setItem('locale', n); return n; });
  }, []);

  const toggleTheme = useCallback(() => {
    setIsDark(d => { localStorage.setItem('isDark', String(!d)); return !d; });
  }, []);

  const loadConfigInternal = useCallback(async (silent = false, fresh = false) => {
    // Silent (background) refresh keeps the current news/venues on screen — no
    // loading spinner, and a failed fetch leaves the existing data untouched.
    // `fresh` bypasses the HTTP cache so an edit isn't hidden by the cache TTL.
    if (!silent) { setCfgL(true); setCfgErr(null); }
    try { setConfig(await fetchConfig({ fresh })); if (silent) setCfgErr(null); }
    catch (e) { if (!silent) setCfgErr(String(e)); }
    finally { if (!silent) setCfgL(false); }
  }, []);

  useEffect(() => { loadConfigInternal(); }, [loadConfigInternal]);

  // Silently refresh news/venues (the config feed) when the tab regains focus,
  // so a newly added/edited item appears without a manual page reload. Throttled
  // so rapid tab switches don't spam the two config requests.
  const lastCfgAt = useRef(0);
  useEffect(() => {
    const refresh = () => {
      if (document.visibilityState !== 'visible') return;
      const now = Date.now();
      if (now - lastCfgAt.current < 15000) return;
      lastCfgAt.current = now;
      loadConfigInternal(true, true); // fresh: don't let the cache hide an edit
    };
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('focus', refresh);
    return () => {
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('focus', refresh);
    };
  }, [loadConfigInternal]);

  // If the user already granted push permission on a past visit, silently
  // refresh this device's FCM token/subscription (tokens rotate over time).
  useEffect(() => { initNotifications().catch(() => {}); }, []);

  const loadCompetition = useCallback(async (url: string, title: string) => {
    setCompTitle(title);
    if (cache.current.has(url)) {
      setComp(cache.current.get(url)!); setCompUrl(url);
      // silent refresh
      fetchCompetition(url).then(d => { cache.current.set(url, d); setComp(d); }).catch(() => {});
      return;
    }
    setCompL(true); setCompErr(null);
    try {
      const d = await fetchCompetition(url);
      cache.current.set(url, d); setComp(d); setCompUrl(url);
    } catch (e) { setCompErr(String(e)); }
    finally { setCompL(false); }
  }, []);

  const refreshCompetition = useCallback(async () => {
    if (!compUrl) return;
    cache.current.delete(compUrl);
    setCompL(true); setCompErr(null);
    try { const d = await fetchCompetition(compUrl); cache.current.set(compUrl, d); setComp(d); }
    catch (e) { setCompErr(String(e)); }
    finally { setCompL(false); }
  }, [compUrl]);

  // Background refresh for the competition live-poll: a fresh (cache-bypassing)
  // fetch with no spinner; a failed fetch leaves the current data on screen.
  const refreshCompetitionSilent = useCallback(async () => {
    if (!compUrl) return;
    try {
      const d = await fetchCompetition(compUrl, { fresh: true });
      cache.current.set(compUrl, d);
      setComp(d);
    } catch { /* keep showing what we have */ }
  }, [compUrl]);

  const refreshConfig = useCallback(() => loadConfigInternal(), [loadConfigInternal]);
  // Silent + fresh config refresh for the news page's in-page poll: no spinner,
  // cache-bypassing, so an edit shows even while the page stays open.
  const refreshConfigSilent = useCallback(() => loadConfigInternal(true, true), [loadConfigInternal]);

  // Recompute the bottom-bar "new items" badges whenever the config feed loads
  // or is silently refreshed. First run seeds the baseline (badge stays 0).
  useEffect(() => {
    if (!config) return;
    setNewNewsCount(countUnseen('news', newsIds(config)));
    setNewVenuesCount(countUnseen('venues', venueIds(config)));
  }, [config]);

  // Called when the user opens the News / Venues page: everything currently in
  // the feed becomes "seen", clearing the badge until something new arrives.
  const markNewsSeen = useCallback(() => {
    if (config) markSeen('news', newsIds(config));
    setNewNewsCount(0);
  }, [config]);
  const markVenuesSeen = useCallback(() => {
    if (config) markSeen('venues', venueIds(config));
    setNewVenuesCount(0);
  }, [config]);

  return (
    <Ctx.Provider value={{ locale, isDark, toggleLocale, toggleTheme, config, configLoading, configError, competition, compLoading, compError, compUrl, compTitle, loadCompetition, refreshCompetition, refreshCompetitionSilent, refreshConfig, refreshConfigSilent, pendingAd, clearAd, showInterstitial, newNewsCount, newVenuesCount, markNewsSeen, markVenuesSeen }}>
      {children}
    </Ctx.Provider>
  );
}
