'use client';

import { Search, X } from 'lucide-react';
import * as React from 'react';

import { cn } from './cn';

export interface SearchFieldProps
  extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'type'> {
  onClear?: () => void;
  clearLabel?: string;
}

export const SearchField = React.forwardRef<HTMLInputElement, SearchFieldProps>(
  ({ className, value, defaultValue, onClear, clearLabel = 'Clear search', ...props }, ref) => {
    const hasValue = String(value ?? defaultValue ?? '').length > 0;
    return (
      <div className="relative">
        <Search
          aria-hidden
          className="pointer-events-none absolute start-3 top-1/2 -translate-y-1/2 text-muted-text"
          size={17}
        />
        <input
          ref={ref}
          type="search"
          value={value}
          defaultValue={defaultValue}
          className={cn(
            'flex h-[var(--control-h-md)] w-full rounded-[var(--radius-md)] border border-border bg-surface-elevated ps-10 pe-10 text-sm text-text shadow-xs',
            'placeholder:text-muted-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus',
            '[&::-webkit-search-cancel-button]:hidden',
            className,
          )}
          {...props}
        />
        {hasValue && onClear && (
          <button
            type="button"
            onClick={onClear}
            aria-label={clearLabel}
            className="absolute end-2 top-1/2 flex size-8 -translate-y-1/2 items-center justify-center rounded-[var(--radius-sm)] text-muted-text hover:bg-surface hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
          >
            <X size={15} aria-hidden />
          </button>
        )}
      </div>
    );
  },
);
SearchField.displayName = 'SearchField';
