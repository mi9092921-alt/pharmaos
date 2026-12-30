'use client';

import {
  Activity,
  Bell,
  BookOpen,
  CheckCircle2,
  CircleAlert,
  Info,
  CalendarCheck,
  ClipboardList,
  CreditCard,
  Eye,
  EyeOff,
  FileText,
  LayoutDashboard,
  LogOut,
  type LucideIcon,
  Package,
  Receipt,
  RotateCcw,
  RefreshCw,
  Settings,
  ShieldCheck,
  ShoppingBag,
  ShoppingCart,
  Smartphone,
  TriangleAlert,
  UserRound,
  Users,
  Palette,
  Menu,
  Search,
  Sun,
  Moon,
  X,
  Plus,
} from 'lucide-react';
import * as React from 'react';

import { cn } from './cn';

/**
 * Thin wrapper over lucide-react so pages never import the library directly —
 * one place to pin sizing/stroke behavior and one swap point if the icon
 * stack ever changes. Icons are stroke-based glyphs (lucide is MIT); arrows
 * that carry direction meaning must be flipped by callers via
 * `rtl:-scale-x-100` — the glyphs themselves stay direction-neutral here.
 */

export const ICONS = {
  dashboard: LayoutDashboard,
  pos: ShoppingCart,
  catalog: BookOpen,
  inventory: Package,
  stocktake: ClipboardList,
  shortages: TriangleAlert,
  purchases: ShoppingBag,
  customers: Users,
  returns: RotateCcw,
  refresh: RefreshCw,
  prescriptions: FileText,
  finance: CreditCard,
  compliance: ShieldCheck,
  cashier: Receipt,
  alerts: TriangleAlert,
  notifications: Bell,
  reports: FileText,
  users: UserRound,
  settings: Settings,
  devices: Smartphone,
  // Wave 1 §5: the operational health screen has its own glyph so the owner
  // can find "is my system healthy?" without reading the menu twice.
  health: Activity,
  about: ShieldCheck,
  palette: Palette,
  menu: Menu,
  search: Search,
  sun: Sun,
  moon: Moon,
  x: X,
  plus: Plus,
  logout: LogOut,
  bell: Bell,
  tone_success: CheckCircle2,
  tone_error: CircleAlert,
  tone_info: Info,
  calendar: CalendarCheck,
  eye: Eye,
  eye_off: EyeOff,
} as const;

export type IconName = keyof typeof ICONS;

export function Icon({
  name,
  className,
  size = 16,
  strokeWidth = 2,
}: {
  name: IconName;
  className?: string;
  size?: number;
  strokeWidth?: number;
}) {
  const Glyph = ICONS[name] as LucideIcon;
  return (
    <Glyph
      size={size}
      strokeWidth={strokeWidth}
      className={cn('shrink-0', className)}
      aria-hidden
    />
  );
}
