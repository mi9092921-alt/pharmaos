'use client';

import { useEffect, useState } from 'react';

import { CommandPalette } from './command-palette';

export function CommandPaletteMount() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setOpen((value) => !value);
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);
  return <CommandPalette open={open} onClose={() => setOpen(false)} />;
}
