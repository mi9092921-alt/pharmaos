import type { Metadata } from 'next';
import { cookies } from 'next/headers';

// Self-hosted fonts (offline-first — no Google Fonts dependency at build OR
// runtime, per CLAUDE.md). Cairo = Arabic UI (ships the Arabic subset),
// Inter = numbers. Family names: 'Cairo Variable' / 'Inter Variable'.
import '@fontsource-variable/cairo/index.css';
import '@fontsource-variable/inter/index.css';

import { Providers } from './providers';
import './globals.css';

async function requestLocale(): Promise<'ar' | 'en'> {
  return (await cookies()).get('pharmaos_locale')?.value === 'en' ? 'en' : 'ar';
}

export async function generateMetadata(): Promise<Metadata> {
  const locale = await requestLocale();
  return locale === 'en'
    ? {
        title: 'PharmaOS — Pharmacy Management System',
        description: 'Offline-first pharmacy management with cloud sync',
        icons: {
          icon: '/brand/pharmaos-icon.svg',
          shortcut: '/brand/pharmaos-icon.svg',
          apple: '/brand/pharmaos-icon.svg',
        },
      }
    : {
        title: 'PharmaOS — نظام إدارة الصيدلية',
        description: 'نظام إدارة صيدلية يعمل offline مع مزامنة سحابية',
        icons: {
          icon: '/brand/pharmaos-icon.svg',
          shortcut: '/brand/pharmaos-icon.svg',
          apple: '/brand/pharmaos-icon.svg',
        },
      };
}

/**
 * Synchronous pre-paint script to apply saved theme & accent before hydration,
 * preventing any light-mode flash when dark mode or a custom accent is active.
 */
const THEME_INIT_SCRIPT = `(function(){try{var d=document.documentElement;var t=localStorage.getItem('pharmaos_theme');var theme=t==='dark'?'dark':'light';d.dataset.theme=theme;d.style.colorScheme=theme;var a=localStorage.getItem('pharmaos_accent');if(a==='blue'||a==='teal'||a==='violet'||a==='amber'){d.dataset.accent=a;}else{d.dataset.accent='blue';}}catch(e){}})();`;

/**
 * Root layout — FULL RTL (CLAUDE.md UX rules: no mixed RTL/LTR in a page).
 * Default locale is Arabic; the i18n config also supports 'en'.
 */
export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const locale = await requestLocale();
  return (
    <html lang={locale} dir={locale === 'ar' ? 'rtl' : 'ltr'} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body className="min-h-screen bg-background text-text antialiased">
        <Providers initialLocale={locale}>{children}</Providers>
      </body>
    </html>
  );
}
