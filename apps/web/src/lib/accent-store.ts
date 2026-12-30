'use client';

export type Accent = 'blue' | 'teal' | 'violet' | 'amber';

export const ACCENT_STORAGE_KEY = 'pharmaos_accent';

/**
 * Accent definitions without raw color literals — actual light/dark palettes
 * live in `apps/web/src/app/globals.css` under `html[data-accent='...']` and
 * `html[data-theme='dark'][data-accent='...']`.
 */
export const ACCENTS: Record<Accent, { label: string }> = {
  blue: { label: 'app_settings.color_blue' },
  teal: { label: 'app_settings.color_teal' },
  violet: { label: 'app_settings.color_violet' },
  amber: { label: 'app_settings.color_amber' },
};

const VALID_ACCENTS = new Set<string>(Object.keys(ACCENTS));

export function applyAccent(accent: Accent) {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.accent = accent;
}

export function initAccent() {
  if (typeof window === 'undefined') return;
  const saved = window.localStorage.getItem(ACCENT_STORAGE_KEY);
  applyAccent(saved && VALID_ACCENTS.has(saved) ? (saved as Accent) : 'blue');
}
