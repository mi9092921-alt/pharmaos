import * as React from 'react';

import { cn } from './cn';

export function OverflowFades({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('relative min-w-0 overflow-x-auto [scrollbar-width:thin]', className)}>
      {children}
    </div>
  );
}
