'use client';
import IphoneInstallButton from './IphoneInstallGuide';

const PLAY_STORE = 'https://play.google.com/store/apps/details?id=com.waellotfy.youthscores&pcampaignid=web_share';

/**
 * "Get the app" box, shared by the home and contact pages: the Android app on
 * Google Play, and an iPhone button with the Safari add-to-home-screen steps.
 */
export default function AppDownload({ isAr }: { isAr: boolean }) {
  return (
    <section className="bg-cardBg border border-bdr rounded-2xl p-5 text-center space-y-3">
      <p className="text-text font-bold text-sm">
        {isAr ? '📱 حمّل التطبيق على هاتفك' : '📱 Get the app on your phone'}
      </p>
      <p className="text-teal text-xs">
        {isAr ? 'إشعارات فورية، ترتيب الفرق، ومتابعة البطولات' : 'Instant notifications, team standings, and tournament tracking'}
      </p>
      <div className="flex flex-wrap justify-center gap-3">
        <a href={PLAY_STORE} target="_blank" rel="noopener noreferrer"
          className="inline-flex items-center gap-2 bg-darkBg border border-aqua/30 text-text text-sm font-bold px-5 py-3 rounded-xl">
          <svg width="18" height="18" viewBox="0 0 512 512" fill="currentColor" className="text-aqua">
            <path d="M325.3 234.3L104.6 13l280.8 161.2-60.1 60.1zM47 0C34 6.8 25.3 19.2 25.3 35.3v441.3c0 16.1 8.7 28.5 21.7 35.3l256-255.4L47 0zm425.6 225.6l-58.9-34.1-65.7 64.5 65.7 64.5 60.1-34.1c17-9.8 17-33.9-.9-60.8zM104.6 499l280.8-161.2-60.1-60.1L104.6 499z"/>
          </svg>
          Google Play
        </a>
        <IphoneInstallButton isAr={isAr} />
      </div>
      <p className="text-hint text-[10px]">
        {isAr ? 'أندرويد: من Google Play · آيفون: اضغط للتعليمات 📲' : 'Android: from Google Play · iPhone: tap for instructions 📲'}
      </p>
    </section>
  );
}
