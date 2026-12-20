'use client';

import { hasPermission } from '@pharmaos/shared';
import { Button, Icon, cn } from '@pharmaos/ui';
import Image from 'next/image';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useState } from 'react';

import { useAuth } from '@/lib/auth-store';
import { t } from '@/lib/i18n';
import { NAV_GROUPS, NAV_ITEMS, type NavItem } from '@/lib/nav';

function Navigation({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const role = useAuth((state) => state.user?.role);
  const visible = NAV_ITEMS.filter(
    (item) => !item.internalOnly && hasPermission(role, item.permission),
  );

  return (
    <nav className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3" aria-label={t('app.name')}>
      {NAV_GROUPS.map((group) => {
        const items = visible.filter((item) => item.section === group.id);
        if (items.length === 0) return null;
        return (
          <div key={group.id}>
            {group.labelKey && (
              <p className="px-3 pb-1 text-[10px] font-semibold uppercase tracking-wide text-muted-text">
                {t(group.labelKey)}
              </p>
            )}
            <div className="space-y-1">
              {items.map((item) => (
                <NavLink
                  key={item.href}
                  item={item}
                  active={pathname === item.href}
                  onNavigate={onNavigate}
                />
              ))}
            </div>
          </div>
        );
      })}
    </nav>
  );
}

function NavLink({
  item,
  active,
  onNavigate,
}: {
  item: NavItem;
  active: boolean;
  onNavigate?: () => void;
}) {
  const label = t(item.labelKey);
  if (!item.ready) {
    return (
      <span
        aria-disabled
        className="flex cursor-not-allowed items-center gap-2 rounded-[var(--radius-md)] px-3 py-2 text-sm text-disabled"
      >
        <Icon name={item.icon} size={15} />
        {label}
      </span>
    );
  }
  return (
    <Link
      href={item.href}
      onClick={onNavigate}
      aria-current={active ? 'page' : undefined}
      className={cn(
        'flex items-center gap-2 rounded-[var(--radius-md)] px-3 py-2.5 text-sm font-semibold transition-colors',
        active
          ? 'bg-primary-50 text-primary-700'
          : 'text-text hover:bg-primary-50 hover:text-primary-700',
      )}
    >
      <Icon name={item.icon} size={16} />
      <span className="truncate">{label}</span>
    </Link>
  );
}

function Brand() {
  return (
    <div className="flex h-16 items-center border-b border-border px-5">
      <Link href="/" aria-label={t('app.name')} className="flex items-center">
        <Image
          src="/brand/pharmaos-lockup.svg"
          alt={t('app.name')}
          width={150}
          height={35}
          priority
        />
      </Link>
    </div>
  );
}

export function Sidebar() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <aside className="hidden h-screen w-64 shrink-0 flex-col border-e border-border bg-surface-elevated lg:flex">
        <Brand />
        <Navigation />
      </aside>

      <div className="fixed bottom-4 start-4 z-40 lg:hidden">
        <Button
          variant="outline"
          size="sm"
          aria-expanded={open}
          aria-controls="mobile-navigation"
          onClick={() => setOpen(true)}
          className="rounded-full bg-surface-elevated shadow-lg"
        >
          <Icon name="menu" size={17} />
          <span className="sr-only">{t('command.navigation')}</span>
        </Button>
      </div>

      {open && (
        <div className="fixed inset-0 z-50 lg:hidden" role="presentation">
          <button
            type="button"
            aria-label={t('command.close')}
            className="absolute inset-0 bg-slate-950/45"
            onClick={() => setOpen(false)}
          />
          <aside
            id="mobile-navigation"
            className="absolute inset-y-0 start-0 flex w-[min(84vw,20rem)] flex-col border-e border-border bg-surface-elevated shadow-2xl"
            aria-label={t('app.name')}
          >
            <Brand />
            <Navigation onNavigate={() => setOpen(false)} />
          </aside>
        </div>
      )}
    </>
  );
}
