'use client';
import { useTT } from '@/components/tla3bny/kit';
import InstallGuide from '@/components/tla3bny/InstallGuide';

export default function ContactPage() {
  const tt = useTT();

  return (
    <div className="space-y-6 max-w-lg mx-auto">
      {/* Intro */}
      <div className="text-center pt-2">
        <div className="text-5xl mb-3">📬</div>
        <h1 className="text-xl font-black text-text mb-2">{tt('اتصل بنا', 'Contact Us')}</h1>
        <p className="text-teal text-sm leading-relaxed">
          {tt(
            'نرحب بجميع استفساراتكم ومقترحاتكم. يمكنكم التواصل معنا عبر الوسائل التالية:',
            'We welcome all your inquiries and suggestions. You can reach us through the following channels:',
          )}
        </p>
      </div>

      {/* WhatsApp */}
      <a href="https://wa.me/+201064428821" target="_blank" rel="noopener noreferrer"
        className="flex items-center gap-4 bg-cardBg border border-[#25D366]/40 rounded-2xl p-5 active:opacity-80 transition-opacity">
        <div className="w-14 h-14 rounded-full bg-[#25D366]/15 flex items-center justify-center flex-shrink-0">
          <span className="text-3xl">💬</span>
        </div>
        <div className="flex-1">
          <p className="text-text font-bold text-base mb-0.5">
            {tt('التواصل والاستفسارات', 'Contact & Inquiries')}
          </p>
          <p className="text-teal text-sm">
            {tt('تسجيل الأكاديميات، البطولات، أو أي معلومات عبر واتساب', 'Academy registration, tournaments, or any info via WhatsApp')}
          </p>
          <div className="mt-3 inline-flex items-center gap-2 bg-[#25D366] text-white text-sm font-bold px-4 py-2 rounded-xl">
            <span>💬</span>
            <span>{tt('واتساب', 'WhatsApp')}</span>
          </div>
        </div>
      </a>

      {/* Email — Technical */}
      <a href="mailto:zyadwael2009@gmail.com"
        className="flex items-center gap-4 bg-cardBg border border-[#EA4335]/40 rounded-2xl p-5 active:opacity-80 transition-opacity">
        <div className="w-14 h-14 rounded-full bg-[#EA4335]/10 flex items-center justify-center flex-shrink-0">
          <span className="text-3xl">📧</span>
        </div>
        <div className="flex-1">
          <p className="text-text font-bold text-base mb-0.5">
            {tt('الاستفسارات البرمجية', 'Technical Inquiries')}
          </p>
          <p className="text-teal text-sm">
            {tt('للاستفسارات التقنية والاقتراحات البرمجية', 'For technical questions and development suggestions')}
          </p>
          <div className="mt-3 inline-flex items-center gap-2 bg-[#EA4335] text-white text-sm font-bold px-4 py-2 rounded-xl">
            <span>📧</span>
            <span>{tt('البريد الإلكتروني', 'Email')}</span>
          </div>
        </div>
      </a>

      {/* Encouragement note */}
      <div className="bg-aqua/5 border border-aqua/20 rounded-xl p-4 text-center">
        <p className="text-teal text-sm leading-relaxed">
          {tt(
            '💡 مقترحاتكم وملاحظاتكم تساعدنا على تطوير المنصة وتحسين تجربتكم',
            '💡 Your suggestions and feedback help us improve the platform and your experience',
          )}
        </p>
      </div>

      {/* Install: tla3bny has no store app, so this shows how to add the site
          to the home screen (iPhone / Android popups). */}
      <InstallGuide />

      <p className="text-center text-bdr text-[10px]">© 2025 Tla3bny · تلاعبني</p>
    </div>
  );
}
