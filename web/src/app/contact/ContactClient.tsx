'use client';
import Link from 'next/link';
import { useApp } from '@/context/AppContext';
import AppBar from '@/components/ui/AppBar';
import AppDownload from '@/components/ui/AppDownload';


export default function ContactPage() {
  const { locale } = useApp();
  const isAr = locale === 'ar';

  return (
    <>
      <AppBar title={isAr ? 'اتصل بنا' : 'Contact Us'} />

      <div className="p-4 space-y-6 max-w-lg mx-auto">

        {/* Intro */}
        <div className="text-center pt-2">
          <div className="text-5xl mb-3">📬</div>
          <p className="text-teal text-sm leading-relaxed">
            {isAr
              ? 'نرحب بجميع استفساراتكم ومقترحاتكم. يمكنكم التواصل معنا عبر الوسائل التالية:'
              : 'We welcome all your inquiries and suggestions. You can reach us through the following channels:'}
          </p>
        </div>

        {/* WhatsApp — Match Results */}
        <a href="https://wa.me/+201064428821" target="_blank" rel="noopener noreferrer"
          className="flex items-center gap-4 bg-cardBg border border-[#25D366]/40 rounded-2xl p-5 active:opacity-80 transition-opacity">
          <div className="w-14 h-14 rounded-full bg-[#25D366]/15 flex items-center justify-center flex-shrink-0">
            <span className="text-3xl">💬</span>
          </div>
          <div className="flex-1">
            <p className="text-text font-bold text-base mb-0.5">
              {isAr ? 'إرسال نتائج المباريات' : 'Submit Match Results'}
            </p>
            <p className="text-teal text-sm">
              {isAr ? 'أرسل نتائج المباريات أو أي معلومات عبر واتساب' : 'Send match results or any info via WhatsApp'}
            </p>
            <div className="mt-3 inline-flex items-center gap-2 bg-[#25D366] text-white text-sm font-bold px-4 py-2 rounded-xl">
              <span>💬</span>
              <span>{isAr ? 'واتساب' : 'WhatsApp'}</span>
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
              {isAr ? 'الاستفسارات البرمجية' : 'Technical Inquiries'}
            </p>
            <p className="text-teal text-sm">
              {isAr ? 'للاستفسارات التقنية والاقتراحات البرمجية' : 'For technical questions and development suggestions'}
            </p>
            <div className="mt-3 inline-flex items-center gap-2 bg-[#EA4335] text-white text-sm font-bold px-4 py-2 rounded-xl">
              <span>📧</span>
              <span>{isAr ? 'البريد الإلكتروني' : 'Email'}</span>
            </div>
          </div>
        </a>

        {/* Encouragement note */}
        <div className="bg-aqua/5 border border-aqua/20 rounded-xl p-4 text-center">
          <p className="text-teal text-sm leading-relaxed">
            {isAr
              ? '💡 مقترحاتكم وملاحظاتكم تساعدنا على تطوير المنصة وتحسين تجربتكم'
              : '💡 Your suggestions and feedback help us improve the platform and your experience'}
          </p>
        </div>

        {/* App download */}
        <AppDownload isAr={isAr} />

        {/* Footer */}
        <footer className="space-y-4">
          <div className="bg-cardBg/50 border border-bdr rounded-xl p-4">
            <p className="text-hint text-[11px] leading-relaxed text-center">
              {isAr
                ? 'هذه البيانات ليست بيانات رسمية وتم جمعها من خلال المتابعة الشخصية للمباريات أو من رسائل أولياء الأمور واللاعبين أو من صفحات التواصل الاجتماعي للأندية.'
                : 'This data is not official and was collected through personal match monitoring, messages from parents and players, or club social media pages.'}
            </p>
          </div>

          <div className="flex flex-wrap justify-center gap-x-4 gap-y-1 text-xs text-hint">
            <Link href="/about"          className="hover:text-aqua">{isAr ? 'من نحن'           : 'About'}</Link>
            <span className="text-bdr">·</span>
            <Link href="/privacy-policy" className="hover:text-aqua">{isAr ? 'سياسة الخصوصية' : 'Privacy Policy'}</Link>
            <span className="text-bdr">·</span>
            <Link href="/terms"          className="hover:text-aqua">{isAr ? 'الشروط والأحكام' : 'Terms'}</Link>
            <span className="text-bdr">·</span>
            <Link href="/contact"        className="hover:text-aqua">{isAr ? 'اتصل بنا'        : 'Contact'}</Link>
          </div>
          <p className="text-center text-bdr text-[10px]">© 2025 Youth Scores · youthscores.org</p>
        </footer>
      </div>
    </>
  );
}
