import { cva, type VariantProps } from 'class-variance-authority';
import * as React from 'react';

import { cn } from './cn';

const buttonVariants = cva(
  'inline-flex items-center justify-center gap-2 rounded-[var(--radius-md)] text-sm font-semibold ' +
    'transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 ' +
    'disabled:pointer-events-none disabled:opacity-60',
  {
    variants: {
      variant: {
        primary: 'bg-primary-600 text-primary-foreground hover:bg-primary-700 shadow-sm',
        secondary: 'bg-secondary-600 text-secondary-foreground hover:bg-secondary-700 shadow-sm',
        outline:
          'border border-border bg-surface-elevated text-text hover:bg-primary-50 hover:text-primary-700 shadow-xs',
        danger: 'bg-danger text-primary-foreground hover:opacity-90 shadow-sm',
        ghost: 'text-text-secondary hover:bg-primary-50 hover:text-primary-700',
      },
      size: {
        // Heights come from the --control-h-* tokens (globals.css) — never
        // hardcode px here. sm 36px stays the dense/table floor (wave UX-1
        // raised it from h-8); md 44px is the default control height so
        // buttons and single-line fields align inside one row; lg 48px is
        // reserved for page-level primary actions.
        sm: 'h-[var(--control-h-sm)] px-3',
        md: 'h-[var(--control-h-md)] px-4',
        lg: 'h-[var(--control-h-lg)] px-6 text-base',
      },
    },
    defaultVariants: { variant: 'primary', size: 'md' },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, type, ...props }, ref) => (
    <button
      ref={ref}
      type={type ?? 'button'}
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  ),
);
Button.displayName = 'Button';
