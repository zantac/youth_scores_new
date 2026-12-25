'use client';
import { useApp } from '@/context/AppContext';
import AdInterstitial from './AdInterstitial';
import { DEFAULT_AD_SETTINGS } from '@/lib/types';

export default function AdOverlay() {
  const { pendingAd, clearAd, config } = useApp();
  if (!pendingAd) return null;
  const { countdown_seconds } = config?.ad_settings ?? DEFAULT_AD_SETTINGS;
  return <AdInterstitial ad={pendingAd} onClose={clearAd} countdownSeconds={countdown_seconds} />;
}
