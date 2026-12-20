import * as React from 'react';

import { cn } from './cn';

export interface StatProps extends React.HTMLAttributes<HTMLDivElement> {
  label: React.ReactNode;
  value: React.ReactNode;
  detail?: React.ReactNode;
  tone?: 'neutral' | 'success' | 'warning' | 'danger' | 'info';
}

const toneClasses = {
  neutral: 'border-border bg-surface-elevated',
  success: 'border-success/25 bg-success-soft',
  warning: 'border-warning/25 bg-warning-soft',
  danger: 'border-danger/25 bg-danger-soft',
  info: 'border-info/25 bg-info-soft',
};

export function Stat({ label, value, detail, tone = 'neutral', className, ...props }: StatProps) {
  return (
    <div
      className={cn(
        'rounded-[var(--radius-lg)] border p-4 shadow-xs',
        toneClasses[tone],
        className,
      )}
      {...props}
    >
      <p className="text-xs font-semibold text-muted-text">{label}</p>
      <p className="mt-2 text-2xl font-bold tabular-nums text-text" data-numeric>
        {value}
      </p>
      {detail && <p className="mt-1 text-xs text-muted-text">{detail}</p>}
    </div>
  );
}
