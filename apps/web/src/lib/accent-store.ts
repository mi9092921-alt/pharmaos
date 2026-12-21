'use client';

export type Accent = 'blue' | 'teal' | 'violet' | 'amber';

export const ACCENT_STORAGE_KEY = 'pharmaos_accent';

export const ACCENTS: Record<
  Accent,
  { label: string; color: string; values: Record<string, string> }
> = {
  blue: {
    label: 'app_settings.color_blue',
    color: '#2563eb',
    values: {
      '--primary-50': '#eff6ff',
      '--primary-500': '#2563eb',
      '--primary-600': '#1d4ed8',
      '--primary-700': '#1e40af',
      '--focus': '#2563eb',
    },
  },
  teal: {
    label: 'app_settings.color_teal',
    color: '#0f766e',
    values: {
      '--primary-50': '#f0fdfa',
      '--primary-500': '#0f766e',
      '--primary-600': '#0d9488',
      '--primary-700': '#115e59',
      '--focus': '#0f766e',
    },
  },
  violet: {
    label: 'app_settings.color_violet',
    color: '#7c3aed',
    values: {
      '--primary-50': '#f5f3ff',
      '--primary-500': '#7c3aed',
      '--primary-600': '#6d28d9',
      '--primary-700': '#5b21b6',
      '--focus': '#7c3aed',
    },
  },
  amber: {
    label: 'app_settings.color_amber',
    color: '#b45309',
    values: {
      '--primary-50': '#fffbeb',
      '--primary-500': '#d97706',
      '--primary-600': '#b45309',
      '--primary-700': '#92400e',
      '--focus': '#d97706',
    },
  },
};

export function applyAccent(accent: Accent) {
  if (typeof document === 'undefined') return;
  Object.entries(ACCENTS[accent].values).forEach(([key, value]) => {
    document.documentElement.style.setProperty(key, value);
  });
  document.documentElement.dataset.accent = accent;
}

export function initAccent() {
  if (typeof window === 'undefined') return;
  const saved = window.localStorage.getItem(ACCENT_STORAGE_KEY) as Accent | null;
  applyAccent(saved && saved in ACCENTS ? saved : 'blue');
}
