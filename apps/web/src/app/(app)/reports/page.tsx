'use client';

import { canSeeFinancial } from '@pharmaos/shared';
import { Badge, Card, CardContent, Label, PageHeader, Select, Spinner, Tabs } from '@pharmaos/ui';

import { DateInput } from '@/components/date-input';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import {
  type AlertSeverity,
  type CustomerAnalyticsReport,
  type ExpiryBucketKey,
  customerAnalyticsExportUrl,
  getCustomerAnalyticsReport,
  getExpiryWasteReport,
  getInventoryValuationReport,
  getMovementReport,
  getProfitLossReport,
  getSalesReport,
  getStockLevelReport,
  getSupplierPerformanceReport,
  listInventoryBranches,
  type MovementType,
  type ProfitLossReport,
  profitLossExportUrl,
  salesReportExportUrl,
  type SalesReport,
  type StockLevelStatus,
  stockLevelExportUrl,
  type SupplierPerformanceReport,
  supplierPerformanceExportUrl,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { t } from '@/lib/i18n';

// tidy up trailing zeros on the wire values (they arrive as e.g. "120.000")
function fmt(n: string): string {
  const num = Number(n);
  return Number.isFinite(num) ? String(num) : n;
}

function todayIso(): string {
  return new Date().toISOString().slice(0, 10);
}

function supplierTodayIso(): string {
  // Supplier order_date is a local business date. Keep this correction scoped
  // to the affected report until the other report filters are reviewed.
  const today = new Date();
  const month = String(today.getMonth() + 1).padStart(2, '0');
  const day = String(today.getDate()).padStart(2, '0');
  return `${today.getFullYear()}-${month}-${day}`;
}

const STOCK_STATUS_TONE: Record<StockLevelStatus, 'success' | 'warning' | 'danger'> = {
  ok: 'success',
  low_stock: 'warning',
  out_of_stock: 'danger',
};

const MOVEMENT_TYPES: MovementType[] = [
  'purchase_in',
  'sale_out',
  'return_in',
  'return_out',
  'adjustment',
  'quarantine',
  'expiry_writeoff',
  'transfer_in',
  'transfer_out',
];

// Mirrors /inventory's own ALERT_BUCKETS/SEV_TONE exactly (same bucket order,
// same severity->Badge-tone mapping) — this report reuses expiry_alerts'
// output verbatim, so its bucket presentation should read identically to the
// operational screen the data already appears on.
const ALERT_BUCKETS: ExpiryBucketKey[] = ['expired', 'within_30', 'within_60', 'within_90'];
const SEV_TONE: Record<AlertSeverity, 'danger' | 'warning'> = {
  danger: 'danger',
  critical: 'danger',
  warning: 'warning',
};

type ReportTab = 'sales' | 'inventory' | 'profit' | 'suppliers' | 'customers';

export default function ReportsPage() {
  const canSales = useAuth((s) => s.hasPermission('reports.sales'));
  const canInventory = useAuth((s) => s.hasPermission('reports.inventory'));
  const canFinancial = useAuth((s) => canSeeFinancial(s.user?.role));
  const canExport = useAuth((s) => s.hasPermission('reports.export'));

  const [branchId, setBranchId] = useState('');
  // Tabs the viewer's permission set actually unlocks (sales/customers share
  // reports.sales; profit/suppliers share canSeeFinancial; inventory is the
  // widest tier the pharmacist holds).
  const availableTabs: ReportTab[] = [
    ...(canSales ? (['sales', 'customers'] as const) : []),
    ...(canInventory ? (['inventory'] as const) : []),
    ...(canFinancial ? (['profit', 'suppliers'] as const) : []),
  ];
  const [tab, setTab] = useState<ReportTab>(availableTabs[0] ?? 'inventory');

  const branchesQuery = useQuery({ queryKey: ['inv-branches'], queryFn: listInventoryBranches });
  const branches = branchesQuery.data ?? [];
  useEffect(() => {
    const first = branches[0];
    if (!branchId && first) setBranchId(first.id);
  }, [branches, branchId]);

  if (branchesQuery.isLoading) {
    return (
      <div className="flex justify-center py-16">
        <Spinner />
      </div>
    );
  }
  if (branches.length === 0) {
    return <p className="py-10 text-center text-muted-text">{t('inventory.no_branch')}</p>;
  }

  // No report tier at all → actionable unauthorized state (not a blank body).
  if (availableTabs.length === 0) {
    return (
      <div className="mx-auto max-w-md space-y-3 py-16 text-center">
        <p className="text-lg font-semibold text-text">{t('errors.E-AUTH-002')}</p>
        <p className="text-sm text-muted-text">{t('require_permission.hint')}</p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <PageHeader
        title={t('reports.title')}
        actions={
          <div className="flex items-center gap-2">
            <Label className="text-xs">{t('reports.branch')}</Label>
            <Select value={branchId} onChange={(e) => setBranchId(e.target.value)}>
              {branches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </Select>
          </div>
        }
      />

      <Tabs
        value={tab}
        onChange={setTab}
        items={[
          {
            value: 'sales',
            label: t('reports.tab_sales'),
            hidden: !availableTabs.includes('sales'),
          },
          {
            value: 'inventory',
            label: t('reports.tab_inventory'),
            hidden: !availableTabs.includes('inventory'),
          },
          {
            value: 'profit',
            label: t('reports.tab_profit'),
            hidden: !availableTabs.includes('profit'),
          },
          {
            value: 'suppliers',
            label: t('reports.tab_suppliers'),
            hidden: !availableTabs.includes('suppliers'),
          },
          {
            value: 'customers',
            label: t('reports.tab_customers'),
            hidden: !availableTabs.includes('customers'),
          },
        ]}
      />

      {tab === 'sales' && canSales && <SalesTab branchId={branchId} canExport={canExport} />}
      {tab === 'inventory' && canInventory && (
        <InventoryTab branchId={branchId} canExport={canExport} canFinancial={canFinancial} />
      )}
      {tab === 'profit' && canFinancial && <ProfitTab branchId={branchId} canExport={canExport} />}
      {tab === 'suppliers' && canFinancial && (
        <SuppliersTab branchId={branchId} canExport={canExport} />
      )}
      {tab === 'customers' && canSales && (
        <CustomersTab branchId={branchId} canExport={canExport} />
      )}
    </div>
  );
}

function KpiCard({ label, value, tone }: { label: string; value: string; tone?: 'danger' }) {
  return (
    <Card>
      <CardContent className="space-y-1 pt-5">
        <div className="text-xs text-muted-text">{label}</div>
        <div
          className={
            'text-2xl font-bold tabular-nums ' + (tone === 'danger' ? 'text-danger' : 'text-text')
          }
        >
          {value}
        </div>
      </CardContent>
    </Card>
  );
}

// ------------------------------ sales (P3-M1) ------------------------------

function SalesTab({ branchId, canExport }: { branchId: string; canExport: boolean }) {
  const [dateFrom, setDateFrom] = useState(todayIso());
  const [dateTo, setDateTo] = useState(todayIso());
  const [granularity, setGranularity] = useState<'day' | 'week' | 'month' | 'year'>('day');

  const reportQuery = useQuery({
    queryKey: ['sales-report', branchId, dateFrom, dateTo, granularity],
    queryFn: () => getSalesReport({ branchId, dateFrom, dateTo, granularity }),
    enabled: !!branchId && dateFrom <= dateTo,
  });

  return (
    <div className="space-y-6">
      <Card>
        <CardContent className="flex flex-wrap items-end gap-3 pt-5">
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_from')}</Label>
            <DateInput
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_from')}
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_to')}</Label>
            <DateInput
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_to')}
            />
          </div>
          {dateFrom > dateTo && (
            <p role="alert" className="text-xs font-medium text-danger">
              {t('reports.range_invalid')}
            </p>
          )}
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.granularity')}</Label>
            <Select
              className="h-9"
              value={granularity}
              onChange={(e) => setGranularity(e.target.value as typeof granularity)}
            >
              <option value="day">{t('reports.granularity_day')}</option>
              <option value="week">{t('reports.granularity_week')}</option>
              <option value="month">{t('reports.granularity_month')}</option>
              <option value="year">{t('reports.granularity_year')}</option>
            </Select>
          </div>
          {canExport && (
            <a
              href={salesReportExportUrl({ branchId, dateFrom, dateTo, granularity })}
              className="ms-auto text-sm font-medium text-primary-600 hover:underline"
            >
              {t('reports.export_csv')}
            </a>
          )}
        </CardContent>
      </Card>

      {reportQuery.isLoading ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : reportQuery.data ? (
        <SalesReportBody data={reportQuery.data} />
      ) : (
        <p className="py-6 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>
      )}
    </div>
  );
}

function SalesReportBody({ data }: { data: SalesReport }) {
  const { summary, trend, by_payment_method, by_refund_method, top_items } = data;
  const chartData = trend.map((p) => ({ bucket: p.bucket, total: Number(p.total) }));

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <KpiCard label={t('reports.gross_sales')} value={summary.gross_sales} />
        <KpiCard label={t('reports.net_sales')} value={summary.net_sales} />
        <KpiCard label={t('reports.tax_total')} value={summary.tax_total} />
        <KpiCard label={t('reports.refunds_total')} value={summary.refunds_total} tone="danger" />
        <KpiCard label={t('reports.invoice_count')} value={String(summary.invoice_count)} />
        <KpiCard label={t('reports.avg_invoice')} value={summary.avg_invoice} />
      </div>

      <Card>
        <CardContent className="pt-6">
          <h2 className="mb-3 text-sm font-semibold text-text">{t('reports.trend')}</h2>
          {chartData.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>
          ) : (
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="bucket" fontSize={12} stroke="var(--muted-text)" />
                  <YAxis fontSize={12} stroke="var(--muted-text)" />
                  <Tooltip />
                  <Line
                    type="monotone"
                    dataKey="total"
                    stroke="var(--primary-600)"
                    strokeWidth={2}
                    dot={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </CardContent>
      </Card>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card>
          <CardContent className="pt-6">
            <h2 className="mb-3 text-sm font-semibold text-text">
              {t('reports.by_payment_method')}
            </h2>
            <MethodTable rows={by_payment_method} />
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <h2 className="mb-3 text-sm font-semibold text-text">
              {t('reports.by_refund_method')}
            </h2>
            <MethodTable rows={by_refund_method} />
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardContent className="pt-6">
          <h2 className="mb-3 text-sm font-semibold text-text">{t('reports.top_items')}</h2>
          {top_items.length === 0 ? (
            <p className="py-4 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-muted-text">
                  <th className="p-2 text-start">{t('reports.medication')}</th>
                  <th className="p-2 text-start">{t('reports.revenue')}</th>
                  <th className="p-2 text-start">{t('reports.qty_sold')}</th>
                </tr>
              </thead>
              <tbody>
                {top_items.map((row) => (
                  <tr key={row.medication_id} className="border-b border-border/60">
                    <td className="p-2 font-medium text-text">{row.name_ar ?? row.name}</td>
                    <td className="p-2 tabular-nums text-text">{row.revenue}</td>
                    <td className="p-2 tabular-nums text-text-secondary">
                      {fmt(row.qty_smallest)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function MethodTable({ rows }: { rows: { method: string; count: number; total: string }[] }) {
  if (rows.length === 0) {
    return <p className="py-4 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>;
  }
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b border-border text-xs text-muted-text">
          <th className="p-2 text-start">{t('reports.method')}</th>
          <th className="p-2 text-start">{t('reports.count')}</th>
          <th className="p-2 text-start">{t('reports.total')}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.method} className="border-b border-border/60">
            <td className="p-2 text-text">{t(`reports.method_${row.method}`)}</td>
            <td className="p-2 tabular-nums text-text-secondary">{row.count}</td>
            <td className="p-2 tabular-nums text-text">{row.total}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// ------------------------------ profit & loss (P3-M4) ------------------------------

function ProfitTab({ branchId, canExport }: { branchId: string; canExport: boolean }) {
  const [dateFrom, setDateFrom] = useState(todayIso());
  const [dateTo, setDateTo] = useState(todayIso());
  const [granularity, setGranularity] = useState<'day' | 'week' | 'month' | 'year'>('day');

  const reportQuery = useQuery({
    queryKey: ['profit-loss-report', branchId, dateFrom, dateTo, granularity],
    queryFn: () => getProfitLossReport({ branchId, dateFrom, dateTo, granularity }),
    enabled: !!branchId && dateFrom <= dateTo,
  });

  return (
    <div className="space-y-6">
      <Card>
        <CardContent className="flex flex-wrap items-end gap-3 pt-5">
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_from')}</Label>
            <DateInput
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_from')}
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_to')}</Label>
            <DateInput
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_to')}
            />
          </div>
          {dateFrom > dateTo && (
            <p role="alert" className="text-xs font-medium text-danger">
              {t('reports.range_invalid')}
            </p>
          )}
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.granularity')}</Label>
            <Select
              className="h-9"
              value={granularity}
              onChange={(e) => setGranularity(e.target.value as typeof granularity)}
            >
              <option value="day">{t('reports.granularity_day')}</option>
              <option value="week">{t('reports.granularity_week')}</option>
              <option value="month">{t('reports.granularity_month')}</option>
              <option value="year">{t('reports.granularity_year')}</option>
            </Select>
          </div>
          {canExport && (
            <a
              href={profitLossExportUrl({ branchId, dateFrom, dateTo, granularity })}
              className="ms-auto text-sm font-medium text-primary-600 hover:underline"
            >
              {t('reports.export_csv')}
            </a>
          )}
        </CardContent>
      </Card>

      {reportQuery.isLoading ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : reportQuery.data ? (
        <ProfitReportBody data={reportQuery.data} />
      ) : (
        <p className="py-6 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>
      )}
    </div>
  );
}

// Same shape as SalesTab's KPI row: wire money strings render verbatim (EGP,
// tabular-nums); a negative operating line reads in the danger tone.
function ProfitReportBody({ data }: { data: ProfitLossReport }) {
  const { summary, trend, by_category, top_items, by_expense_category } = data;
  const chartData = trend.map((p) => ({
    bucket: p.bucket,
    revenue: Number(p.revenue),
    gross_profit: Number(p.gross_profit),
    expenses: Number(p.expenses),
  }));

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <KpiCard label={t('reports.pl_revenue')} value={summary.net_revenue} />
        <KpiCard label={t('reports.pl_cogs')} value={summary.net_cogs} />
        <KpiCard
          label={t('reports.pl_gross_profit')}
          value={
            summary.gross_margin_percent
              ? `${summary.gross_profit} (${summary.gross_margin_percent}%)`
              : summary.gross_profit
          }
        />
        <KpiCard label={t('reports.pl_expenses')} value={summary.expenses_total} tone="danger" />
        <KpiCard
          label={t('reports.pl_operating_profit')}
          value={summary.operating_profit}
          tone={Number(summary.operating_profit) < 0 ? 'danger' : undefined}
        />
        <KpiCard label={t('reports.invoice_count')} value={String(summary.invoice_count)} />
      </div>

      <Card>
        <CardContent className="pt-6">
          <h2 className="mb-3 text-sm font-semibold text-text">{t('reports.pl_trend')}</h2>
          {chartData.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>
          ) : (
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="bucket" fontSize={12} stroke="var(--muted-text)" />
                  <YAxis fontSize={12} stroke="var(--muted-text)" />
                  <Tooltip />
                  <Legend />
                  <Bar dataKey="revenue" name={t('reports.pl_revenue')} fill="var(--primary-600)" />
                  <Bar dataKey="expenses" name={t('reports.pl_expenses')} fill="var(--warning)" />
                  <Line
                    type="monotone"
                    dataKey="gross_profit"
                    name={t('reports.pl_gross_profit')}
                    stroke="var(--success)"
                    strokeWidth={2}
                    dot={false}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          )}
        </CardContent>
      </Card>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card>
          <CardContent className="pt-6">
            <h2 className="mb-3 text-sm font-semibold text-text">{t('reports.pl_by_category')}</h2>
            {by_category.length === 0 ? (
              <p className="py-4 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>
            ) : (
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border text-xs text-muted-text">
                    <th className="p-2 text-start">{t('reports.pl_category')}</th>
                    <th className="p-2 text-start">{t('reports.pl_profit')}</th>
                    <th className="p-2 text-start">{t('reports.pl_margin')}</th>
                  </tr>
                </thead>
                <tbody>
                  {by_category.map((row) => (
                    <tr
                      key={row.category_id ?? 'uncategorized'}
                      className="border-b border-border/60"
                    >
                      <td className="p-2 font-medium text-text">
                        {row.name_ar ?? t('reports.pl_uncategorized')}
                      </td>
                      <td className="p-2 tabular-nums text-text">{row.profit}</td>
                      <td className="p-2 tabular-nums text-text-secondary">
                        {row.margin_percent ? `${row.margin_percent}%` : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardContent className="pt-6">
            <h2 className="mb-3 text-sm font-semibold text-text">
              {t('reports.pl_expense_categories')}
            </h2>
            {by_expense_category.length === 0 ? (
              <p className="py-4 text-center text-sm text-muted-text">
                {t('reports.pl_no_expenses')}
              </p>
            ) : (
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border text-xs text-muted-text">
                    <th className="p-2 text-start">{t('reports.pl_category')}</th>
                    <th className="p-2 text-start">{t('reports.total')}</th>
                  </tr>
                </thead>
                <tbody>
                  {by_expense_category.map((row) => (
                    <tr key={row.expense_category_id} className="border-b border-border/60">
                      <td className="p-2 font-medium text-text">{row.name_ar}</td>
                      <td className="p-2 tabular-nums text-text">{row.total}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardContent className="pt-6">
          <h2 className="mb-3 text-sm font-semibold text-text">{t('reports.pl_top_items')}</h2>
          {top_items.length === 0 ? (
            <p className="py-4 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-muted-text">
                  <th className="p-2 text-start">{t('reports.medication')}</th>
                  <th className="p-2 text-start">{t('reports.revenue')}</th>
                  <th className="p-2 text-start">{t('reports.pl_cogs')}</th>
                  <th className="p-2 text-start">{t('reports.pl_profit')}</th>
                  <th className="p-2 text-start">{t('reports.pl_margin')}</th>
                </tr>
              </thead>
              <tbody>
                {top_items.map((row) => (
                  <tr key={row.medication_id} className="border-b border-border/60">
                    <td className="p-2 font-medium text-text">
                      {row.name_ar ?? row.name ?? t('reports.pl_uncategorized')}
                    </td>
                    <td className="p-2 tabular-nums text-text">{row.revenue}</td>
                    <td className="p-2 tabular-nums text-text-secondary">{row.cogs}</td>
                    <td className="p-2 tabular-nums text-text">{row.profit}</td>
                    <td className="p-2 tabular-nums text-text-secondary">
                      {row.margin_percent ? `${row.margin_percent}%` : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

// ------------------------------ suppliers (P3-M5) ------------------------------

function SuppliersTab({ branchId, canExport }: { branchId: string; canExport: boolean }) {
  const [dateFrom, setDateFrom] = useState(supplierTodayIso());
  const [dateTo, setDateTo] = useState(supplierTodayIso());
  const reportQuery = useQuery({
    queryKey: ['supplier-performance-report', branchId, dateFrom, dateTo],
    queryFn: () => getSupplierPerformanceReport({ branchId, dateFrom, dateTo }),
    enabled: !!branchId && dateFrom <= dateTo,
  });

  return (
    <div className="space-y-6">
      <Card>
        <CardContent className="flex flex-wrap items-end gap-3 pt-5">
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_from')}</Label>
            <DateInput
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_from')}
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_to')}</Label>
            <DateInput
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_to')}
            />
          </div>
          {dateFrom > dateTo && (
            <p role="alert" className="text-xs font-medium text-danger">
              {t('reports.range_invalid')}
            </p>
          )}
          {canExport && (
            <a
              href={supplierPerformanceExportUrl({ branchId, dateFrom, dateTo })}
              className="ms-auto text-sm font-medium text-primary-600 hover:underline"
            >
              {t('reports.export_csv')}
            </a>
          )}
        </CardContent>
      </Card>

      {reportQuery.isLoading ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : reportQuery.data ? (
        <SuppliersReportBody data={reportQuery.data} />
      ) : (
        <p className="py-6 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>
      )}
    </div>
  );
}

function SuppliersReportBody({ data }: { data: SupplierPerformanceReport }) {
  const { summary, suppliers } = data;
  const chartData = suppliers.slice(0, 8).map((s) => ({
    name: s.name,
    ordered: Number(s.ordered_value),
    received: Number(s.received_value),
  }));

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <KpiCard label={t('reports.supplier_count')} value={String(summary.supplier_count)} />
        <KpiCard label={t('reports.sup_po_count')} value={String(summary.po_count)} />
        <KpiCard label={t('reports.sup_ordered_value')} value={summary.total_ordered_value} />
        <KpiCard
          label={t('reports.sup_fill_rate')}
          value={summary.fill_rate_percent ? `${summary.fill_rate_percent}%` : '—'}
        />
        <KpiCard
          label={t('reports.sup_full_supply')}
          value={summary.full_supply_rate_percent ? `${summary.full_supply_rate_percent}%` : '—'}
        />
        <KpiCard label={t('reports.sup_lead_time')} value={summary.avg_lead_time_days ?? '—'} />
      </div>

      {chartData.length > 0 && (
        <Card>
          <CardContent className="pt-6">
            <h2 className="mb-3 text-sm font-semibold text-text">{t('reports.sup_chart')}</h2>
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="name" fontSize={11} stroke="var(--muted-text)" />
                  <YAxis fontSize={12} stroke="var(--muted-text)" />
                  <Tooltip />
                  <Legend />
                  <Bar
                    dataKey="ordered"
                    name={t('reports.sup_chart_ordered')}
                    fill="var(--primary-600)"
                  />
                  <Bar
                    dataKey="received"
                    name={t('reports.sup_chart_received')}
                    fill="var(--success)"
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardContent className="pt-6">
          {suppliers.length === 0 ? (
            <p className="py-4 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-muted-text">
                  <th className="p-2 text-start">{t('reports.supplier')}</th>
                  <th className="p-2 text-start">{t('reports.sup_po_count')}</th>
                  <th className="p-2 text-start">{t('reports.sup_ordered_value')}</th>
                  <th className="p-2 text-start">{t('reports.sup_received_value')}</th>
                  <th className="p-2 text-start">{t('reports.sup_fill_rate')}</th>
                  <th className="p-2 text-start">{t('reports.sup_full_supply')}</th>
                  <th className="p-2 text-start">{t('reports.sup_lead_time')}</th>
                </tr>
              </thead>
              <tbody>
                {suppliers.map((row) => (
                  <tr key={row.supplier_id} className="border-b border-border/60">
                    <td className="p-2 font-medium text-text">{row.name}</td>
                    <td className="p-2 tabular-nums text-text-secondary">{row.po_count}</td>
                    <td className="p-2 tabular-nums text-text">{row.ordered_value}</td>
                    <td className="p-2 tabular-nums text-text-secondary">{row.received_value}</td>
                    <td className="p-2 tabular-nums text-text">
                      {row.fill_rate_percent ? `${row.fill_rate_percent}%` : '—'}
                    </td>
                    <td className="p-2 tabular-nums text-text">
                      {row.full_supply_rate_percent ? `${row.full_supply_rate_percent}%` : '—'}
                    </td>
                    <td className="p-2 tabular-nums text-text-secondary">
                      {row.avg_lead_time_days ?? '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

// ------------------------------ customers (P3-M5) ------------------------------

function CustomersTab({ branchId, canExport }: { branchId: string; canExport: boolean }) {
  const [dateFrom, setDateFrom] = useState(todayIso());
  const [dateTo, setDateTo] = useState(todayIso());
  const reportQuery = useQuery({
    queryKey: ['customer-analytics-report', branchId, dateFrom, dateTo],
    queryFn: () => getCustomerAnalyticsReport({ branchId, dateFrom, dateTo, topLimit: 20 }),
    enabled: !!branchId && dateFrom <= dateTo,
  });

  return (
    <div className="space-y-6">
      <Card>
        <CardContent className="flex flex-wrap items-end gap-3 pt-5">
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_from')}</Label>
            <DateInput
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_from')}
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_to')}</Label>
            <DateInput
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_to')}
            />
          </div>
          {dateFrom > dateTo && (
            <p role="alert" className="text-xs font-medium text-danger">
              {t('reports.range_invalid')}
            </p>
          )}
          {canExport && (
            <a
              href={customerAnalyticsExportUrl({ branchId, dateFrom, dateTo })}
              className="ms-auto text-sm font-medium text-primary-600 hover:underline"
            >
              {t('reports.export_csv')}
            </a>
          )}
        </CardContent>
      </Card>

      {reportQuery.isLoading ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : reportQuery.data ? (
        <CustomersReportBody data={reportQuery.data} />
      ) : (
        <p className="py-6 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>
      )}
    </div>
  );
}

function CustomersReportBody({ data }: { data: CustomerAnalyticsReport }) {
  const { summary, customers } = data;
  const chartData = customers
    .slice(0, 8)
    .map((c) => ({ name: c.name ?? c.customer_id.slice(0, 8), net: Number(c.net_spend) }));

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <KpiCard label={t('reports.cust_active')} value={String(summary.customer_count)} />
        <KpiCard label={t('reports.cust_gross_spend')} value={summary.gross_spend} />
        <KpiCard label={t('reports.cust_net_spend')} value={summary.net_spend} />
        <KpiCard
          label={t('reports.cust_avg_spend')}
          value={summary.avg_spend_per_customer ?? '—'}
        />
      </div>

      <Card>
        <CardContent className="pt-6">
          <h2 className="mb-1 text-sm font-semibold text-text">{t('reports.cust_top')}</h2>
          <p className="mb-3 text-xs text-muted-text">{t('reports.rfm_note')}</p>
          {customers.length === 0 ? (
            <p className="py-4 text-center text-sm text-muted-text">{t('reports.no_customers')}</p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-muted-text">
                  <th className="p-2 text-start">{t('reports.customer')}</th>
                  <th className="p-2 text-start">{t('reports.cust_invoices')}</th>
                  <th className="p-2 text-start">{t('reports.cust_refunds')}</th>
                  <th className="p-2 text-start">{t('reports.cust_net_spend')}</th>
                  <th className="p-2 text-start">{t('reports.cust_last_purchase')}</th>
                  <th className="p-2 text-start">{t('reports.cust_recency')}</th>
                  <th className="p-2 text-start">{t('reports.cust_loyalty')}</th>
                </tr>
              </thead>
              <tbody>
                {customers.map((row) => (
                  <tr key={row.customer_id} className="border-b border-border/60">
                    <td className="p-2 font-medium text-text">
                      {row.name ?? '—'}
                      {row.phone && (
                        <span className="ms-2 text-xs text-muted-text">{row.phone}</span>
                      )}
                    </td>
                    <td className="p-2 tabular-nums text-text-secondary">{row.invoice_count}</td>
                    <td className="p-2 tabular-nums text-text-secondary">
                      {row.refund_count > 0 ? row.refund_count : '—'}
                    </td>
                    <td className="p-2 tabular-nums text-text">{row.net_spend}</td>
                    <td className="p-2 tabular-nums text-text-secondary">
                      {row.last_purchase ?? '—'}
                    </td>
                    <td className="p-2 tabular-nums text-text-secondary">
                      {row.recency_days ?? '—'}
                    </td>
                    <td className="p-2 tabular-nums text-text">{row.loyalty_points}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>

      {chartData.length > 0 && (
        <Card>
          <CardContent className="pt-6">
            <h2 className="mb-3 text-sm font-semibold text-text">{t('reports.cust_net_spend')}</h2>
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="name" fontSize={11} stroke="var(--muted-text)" />
                  <YAxis fontSize={12} stroke="var(--muted-text)" />
                  <Tooltip />
                  <Bar dataKey="net" fill="var(--primary-600)" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

// ------------------------------ inventory (P3-M2) ------------------------------

function InventoryTab({
  branchId,
  canExport,
  canFinancial,
}: {
  branchId: string;
  canExport: boolean;
  canFinancial: boolean;
}) {
  const [sub, setSub] = useState<'stock' | 'valuation' | 'movement' | 'expiry'>('stock');
  return (
    <div className="space-y-4">
      <Tabs
        value={sub}
        onChange={setSub}
        items={[
          { value: 'stock', label: t('reports.inv_tab_stock_level') },
          // D53: the valuation report IS cost (quantity x purchase price), so its
          // tab is not offered to a role the API would answer 403 to.
          { value: 'valuation', label: t('reports.inv_tab_valuation'), hidden: !canFinancial },
          { value: 'movement', label: t('reports.inv_tab_movement') },
          { value: 'expiry', label: t('reports.tab_expiry_waste') },
        ]}
      />
      {sub === 'stock' && <StockLevelSubTab branchId={branchId} canExport={canExport} />}
      {sub === 'valuation' && canFinancial && <ValuationSubTab branchId={branchId} />}
      {sub === 'movement' && <MovementSubTab branchId={branchId} />}
      {sub === 'expiry' && <ExpiryWasteSubTab branchId={branchId} canFinancial={canFinancial} />}
    </div>
  );
}

function StockLevelSubTab({ branchId, canExport }: { branchId: string; canExport: boolean }) {
  const [lowStockOnly, setLowStockOnly] = useState(false);
  const query = useQuery({
    queryKey: ['stock-level-report', branchId, lowStockOnly],
    queryFn: () => getStockLevelReport({ branchId, lowStockOnly, limit: 100 }),
    enabled: !!branchId,
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <label className="flex items-center gap-2 text-sm text-text-secondary">
          <input
            type="checkbox"
            checked={lowStockOnly}
            onChange={(e) => setLowStockOnly(e.target.checked)}
          />
          {t('reports.low_stock_only')}
        </label>
        {canExport && (
          <a
            href={stockLevelExportUrl({ branchId, lowStockOnly })}
            className="text-sm font-medium text-primary-600 hover:underline"
          >
            {t('reports.export_csv')}
          </a>
        )}
      </div>

      {query.isLoading ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : query.data ? (
        <>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <KpiCard
              label={t('reports.total_skus')}
              value={String(query.data.summary.total_skus)}
            />
            <KpiCard
              label={t('reports.low_stock_count')}
              value={String(query.data.summary.low_stock_count)}
            />
            <KpiCard
              label={t('reports.out_of_stock_count')}
              value={String(query.data.summary.out_of_stock_count)}
              tone="danger"
            />
          </div>
          <Card>
            <CardContent className="pt-6">
              {query.data.items.length === 0 ? (
                <p className="py-4 text-center text-sm text-muted-text">
                  {t('reports.empty_range')}
                </p>
              ) : (
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-border text-xs text-muted-text">
                      <th className="p-2 text-start">{t('reports.medication')}</th>
                      <th className="p-2 text-start">{t('reports.on_hand')}</th>
                      <th className="p-2 text-start">{t('reports.reorder_point')}</th>
                      <th className="p-2 text-start">{t('inventory.status')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {query.data.items.map((row) => (
                      <tr key={row.medication_id} className="border-b border-border/60">
                        <td className="p-2 font-medium text-text">
                          {row.trade_name_ar ?? row.trade_name}
                        </td>
                        <td className="p-2 tabular-nums text-text">{fmt(row.cached_quantity)}</td>
                        <td className="p-2 tabular-nums text-text-secondary">
                          {row.reorder_point ? fmt(row.reorder_point) : '—'}
                        </td>
                        <td className="p-2">
                          <Badge tone={STOCK_STATUS_TONE[row.status]}>
                            {t(`reports.status_${row.status}`)}
                          </Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </CardContent>
          </Card>
        </>
      ) : null}
    </div>
  );
}

function ValuationSubTab({ branchId }: { branchId: string }) {
  const query = useQuery({
    queryKey: ['valuation-report', branchId],
    queryFn: () => getInventoryValuationReport({ branchId, limit: 100 }),
    enabled: !!branchId,
  });

  if (query.isLoading) {
    return (
      <div className="flex justify-center py-8">
        <Spinner />
      </div>
    );
  }
  const data = query.data;
  if (!data) return null;

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <KpiCard label={t('reports.sellable_value')} value={data.totals.sellable_value} />
        <KpiCard label={t('reports.locked_value')} value={data.totals.locked_value} tone="danger" />
      </div>
      <Card>
        <CardContent className="pt-6">
          {data.items.length === 0 ? (
            <p className="py-4 text-center text-sm text-muted-text">{t('reports.empty_range')}</p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-muted-text">
                  <th className="p-2 text-start">{t('reports.medication')}</th>
                  <th className="p-2 text-start">{t('reports.quantity')}</th>
                  <th className="p-2 text-start">{t('reports.value')}</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((row) => (
                  <tr key={row.medication_id} className="border-b border-border/60">
                    <td className="p-2 font-medium text-text">
                      {row.trade_name_ar ?? row.trade_name}
                    </td>
                    <td className="p-2 tabular-nums text-text-secondary">{fmt(row.quantity)}</td>
                    <td className="p-2 tabular-nums text-text">{row.value}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function MovementSubTab({ branchId }: { branchId: string }) {
  const [dateFrom, setDateFrom] = useState(todayIso());
  const [dateTo, setDateTo] = useState(todayIso());
  const query = useQuery({
    queryKey: ['movement-report', branchId, dateFrom, dateTo],
    queryFn: () => getMovementReport({ branchId, dateFrom, dateTo }),
    enabled: !!branchId && dateFrom <= dateTo,
  });

  return (
    <div className="space-y-6">
      <Card>
        <CardContent className="flex flex-wrap items-end gap-3 pt-5">
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_from')}</Label>
            <DateInput
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_from')}
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_to')}</Label>
            <DateInput
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_to')}
            />
          </div>
          {dateFrom > dateTo && (
            <p role="alert" className="text-xs font-medium text-danger">
              {t('reports.range_invalid')}
            </p>
          )}
        </CardContent>
      </Card>

      {query.isLoading ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : query.data ? (
        <>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <KpiCard
              label={t('reports.total_movements')}
              value={String(query.data.total_movements)}
            />
          </div>

          <Card>
            <CardContent className="pt-6">
              <h2 className="mb-3 text-sm font-semibold text-text">{t('reports.by_type')}</h2>
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border text-xs text-muted-text">
                    <th className="p-2 text-start">{t('reports.by_type')}</th>
                    <th className="p-2 text-start">{t('reports.count')}</th>
                    <th className="p-2 text-start">{t('reports.quantity')}</th>
                  </tr>
                </thead>
                <tbody>
                  {MOVEMENT_TYPES.map((mt) => {
                    const row = query.data.by_type[mt];
                    return (
                      <tr key={mt} className="border-b border-border/60">
                        <td className="p-2 text-text">{t(`reports.movement_${mt}`)}</td>
                        <td className="p-2 tabular-nums text-text-secondary">{row.count}</td>
                        <td className="p-2 tabular-nums text-text">{fmt(row.net_quantity)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </CardContent>
          </Card>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card>
              <CardContent className="pt-6">
                <h2 className="mb-3 text-sm font-semibold text-text">{t('reports.fast_movers')}</h2>
                <MoverTable rows={query.data.fast_movers} />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-6">
                <h2 className="mb-3 text-sm font-semibold text-text">{t('reports.slow_movers')}</h2>
                <MoverTable rows={query.data.slow_movers} />
              </CardContent>
            </Card>
          </div>
        </>
      ) : null}
    </div>
  );
}

function ExpiryWasteSubTab({
  branchId,
  canFinancial,
}: {
  branchId: string;
  canFinancial: boolean;
}) {
  const [dateFrom, setDateFrom] = useState(todayIso());
  const [dateTo, setDateTo] = useState(todayIso());
  const query = useQuery({
    queryKey: ['expiry-waste-report', branchId, dateFrom, dateTo],
    queryFn: () => getExpiryWasteReport({ branchId, dateFrom, dateTo }),
    enabled: !!branchId && dateFrom <= dateTo,
  });

  return (
    <div className="space-y-6">
      <Card>
        <CardContent className="flex flex-wrap items-end gap-3 pt-5">
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_from')}</Label>
            <DateInput
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_from')}
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">{t('reports.date_to')}</Label>
            <DateInput
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="h-9"
              aria-label={t('reports.date_to')}
            />
          </div>
          {dateFrom > dateTo && (
            <p role="alert" className="text-xs font-medium text-danger">
              {t('reports.range_invalid')}
            </p>
          )}
        </CardContent>
      </Card>

      {query.isLoading ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : query.data ? (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {ALERT_BUCKETS.map((key) => {
              const bucket = query.data.buckets[key];
              return (
                <Card key={key}>
                  <CardContent className="space-y-1 pt-5">
                    <div className="flex items-center justify-between">
                      <span className="text-xs text-muted-text">
                        {t(`inventory.bucket_${key}`)}
                      </span>
                      <Badge tone={SEV_TONE[bucket.severity]}>
                        {t(`inventory.severity_${bucket.severity}`)}
                      </Badge>
                    </div>
                    <div className="text-2xl font-bold tabular-nums text-text">{bucket.count}</div>
                    <div className="text-xs tabular-nums text-muted-text">
                      {canFinancial ? `${bucket.total_value} — ` : ''}
                      {fmt(bucket.total_quantity)}
                    </div>
                  </CardContent>
                </Card>
              );
            })}
          </div>

          {canFinancial && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <KpiCard
                label={t('reports.expired_value')}
                tone="danger"
                value={query.data.expired_value}
              />
              <KpiCard
                label={t('reports.locked_value')}
                tone="danger"
                value={query.data.locked_value}
              />
              <div className="space-y-1">
                <KpiCard
                  label={t('reports.waste_value')}
                  tone="danger"
                  value={query.data.waste_swept.value}
                />
                {query.data.waste_swept.count > 0 && (
                  <p className="text-xs text-muted-text">
                    {t('reports.waste_count')}: {query.data.waste_swept.count}
                  </p>
                )}
              </div>
            </div>
          )}

          {canFinancial && (
            <Card>
              <CardContent className="pt-6">
                <h2 className="mb-3 text-sm font-semibold text-text">
                  {t('reports.expiry_trend')}
                </h2>
                <div className="h-64">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={query.data.trend.map((w) => ({
                        label: `${t('reports.week')} ${w.week + 1}`,
                        value: Number(w.value),
                      }))}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                      <XAxis dataKey="label" fontSize={11} stroke="var(--muted-text)" />
                      <YAxis fontSize={12} stroke="var(--muted-text)" />
                      <Tooltip />
                      <Bar dataKey="value" fill="var(--warning)" />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </CardContent>
            </Card>
          )}

          {ALERT_BUCKETS.map((key) => {
            const bucket = query.data.buckets[key];
            if (bucket.batches.length === 0) return null;
            return (
              <Card key={key}>
                <CardContent className="pt-6">
                  <h2 className="mb-3 text-sm font-semibold text-text">
                    {t(`inventory.bucket_${key}`)}
                  </h2>
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b border-border text-xs text-muted-text">
                        <th className="p-2 text-start">{t('inventory.medication')}</th>
                        <th className="p-2 text-start">{t('inventory.batch_number')}</th>
                        <th className="p-2 text-start">{t('inventory.expiry')}</th>
                        <th className="p-2 text-start">{t('inventory.days_left')}</th>
                        <th className="p-2 text-start">{t('inventory.quantity')}</th>
                        {canFinancial && <th className="p-2 text-start">{t('inventory.value')}</th>}
                      </tr>
                    </thead>
                    <tbody>
                      {bucket.batches.map((row) => (
                        <tr key={row.batch_id} className="border-b border-border/60">
                          <td className="p-2 font-medium text-text">
                            {row.trade_name_ar ?? row.trade_name}
                          </td>
                          <td className="p-2 text-text-secondary">{row.batch_number}</td>
                          <td className="p-2 tabular-nums text-text-secondary">
                            {row.expiry_date}
                          </td>
                          <td className="p-2 tabular-nums text-text-secondary">{row.days_left}</td>
                          <td className="p-2 tabular-nums text-text">{fmt(row.quantity)}</td>
                          {canFinancial && (
                            <td className="p-2 tabular-nums text-text">{row.value}</td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </CardContent>
              </Card>
            );
          })}
        </>
      ) : null}
    </div>
  );
}

function MoverTable({
  rows,
}: {
  rows: {
    medication_id: string;
    trade_name: string;
    trade_name_ar: string | null;
    qty_sold: string;
  }[];
}) {
  if (rows.length === 0) {
    return <p className="py-4 text-center text-sm text-muted-text">{t('reports.no_movers')}</p>;
  }
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b border-border text-xs text-muted-text">
          <th className="p-2 text-start">{t('reports.medication')}</th>
          <th className="p-2 text-start">{t('reports.qty_sold')}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.medication_id} className="border-b border-border/60">
            <td className="p-2 font-medium text-text">{row.trade_name_ar ?? row.trade_name}</td>
            <td className="p-2 tabular-nums text-text">{fmt(row.qty_sold)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
