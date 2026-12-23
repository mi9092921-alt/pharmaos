'use client';

import { useEffect, useState } from 'react';

import { t } from '@/lib/i18n';

/** Minimize / maximize / close for the frameless desktop window. */
export function NativeWindowControls() {
  const [available, setAvailable] = useState(false);

  useEffect(() => {
    setAvailable(Boolean(window.pharmaos?.windowControls));
  }, []);

  if (!available) return null;

  const control = (action: 'minimize' | 'toggleMaximize' | 'close') => {
    const handler = window.pharmaos?.windowControls?.[action];
    if (handler) void handler();
  };

  return (
    <div className="pharma-native-controls" aria-label={t('window.controls_label')}>
      <button
        type="button"
        title={t('window.minimize')}
        aria-label={t('window.minimize')}
        onClick={() => control('minimize')}
      >
        <span aria-hidden="true">—</span>
      </button>
      <button
        type="button"
        title={t('window.maximize')}
        aria-label={t('window.maximize')}
        onClick={() => control('toggleMaximize')}
      >
        <span aria-hidden="true">□</span>
      </button>
      <button
        type="button"
        title={t('window.close')}
        aria-label={t('window.close')}
        className="is-close"
        onClick={() => control('close')}
      >
        <span aria-hidden="true">×</span>
      </button>
    </div>
  );
}

/** For screens without a top bar (sign-in, licence, boot error, password change). */
export function FloatingWindowControls() {
  return (
    <div className="fixed end-2 top-2 z-[80]">
      <NativeWindowControls />
    </div>
  );
}
