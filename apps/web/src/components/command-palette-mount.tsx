'use client';

import { useEffect, useState } from 'react';

import { CommandPalette } from './command-palette';

export function CommandPaletteMount() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      // Physical key: works under the Arabic layout too.
      if ((event.ctrlKey || event.metaKey) && event.code === 'KeyK') {
        event.preventDefault();
        // Never stack over a payment or confirm dialog.
        setOpen((value) => !value && !document.querySelector('[role="dialog"]'));
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);
  return <CommandPalette open={open} onClose={() => setOpen(false)} />;
}
