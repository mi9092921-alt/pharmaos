'use client';

/**
 * Catalog trust (ثقة الكاتلوج) — the two screens that let a pharmacist trust what
 * is in his catalog, without reading a single code or identifier:
 *
 *   1. مراجعة الصفوف المحجوزة — the rows the import held back, WHY each one was
 *      held, and one decision per row: add it (with the missing detail typed in),
 *      say it is a product already in the catalog, or set it aside with a reason.
 *   2. تغطية الكاتلوج — what the catalog holds, what it is missing, and how much of
 *      it can actually be sold at the counter today.
 *
 * Design rules this screen follows (owner's bar: the people using it may have
 * little computer experience):
 *   - Arabic first, plain words, no codes, no IDs, no table of technical columns.
 *   - One action per step: the button that adds the row also saves the typed
 *     detail, so there is never a separate "save" to remember.
 *   - A reason is always shown in words. A raw code that has no sentence falls back
 *     to a general sentence rather than leaking the code onto the screen.
 *   - Errors say what to do next, not what failed.
 */

import { Badge, Button, Card, CardContent, Input, Label, QueryState, Tabs } from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { apiFetch } from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { listSeparator } from '@/lib/format';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';

interface HeldRow {
  id: string;
  source_row: number;
  status: string;
  reason_code: string;
  internal_code: string | null;
  trade_name_en: string | null;
  trade_name_ar: string | null;
  manufacturer: string | null;
  scientific_name: string | null;
  existing_medication_id: string | null;
  existing_product: string | null;
  decision: string | null;
  decided_by_name: string | null;
  decided_at: string | null;
  decision_note: string | null;
}

interface HeldList {
  items: HeldRow[];
  total: number;
  counts: {
    held: number;
    accepted: number;
    rejected: number;
    by_reason: { reason_code: string; rows: number }[];
  };
}

interface CoverageItem {
  medication_id: string;
  trade_name: string;
  trade_name_ar: string | null;
  sellable_levels: number;
  identity_present: boolean;
  ingredient_present: boolean;
  barcode_present: boolean;
  price_present: boolean;
  packaging_present: boolean;
  saleable: boolean;
  missing: string[];
  identity_verified: boolean;
  barcode_verified: boolean;
  price_verified: boolean;
}

interface CoverageSummary {
  products: number;
  saleable: number;
  not_saleable: number;
  saleable_pct: number;
  axes: Record<string, { present: number; missing: number; present_pct: number }>;
  gaps: { code: string; axis: string; products: number; pct: number }[];
}

/**
 * Codes -> the sentence a pharmacist reads.
 *
 * Every lookup below is a literal t('…') in a switch rather than a map to a key:
 * the i18n gate can only verify keys it can see, and a dynamic key would either
 * fail the gate or ship an untranslated sentence. A code with no sentence falls
 * back to a general one, so a raw identifier can never reach the screen.
 */
function reasonText(code: string): string {
  switch (code) {
    case 'no_licence_holder':
      return t('trust.reason.no_licence_holder');
    case 'licence_holder_unregistered':
      return t('trust.reason.licence_holder_unregistered');
    case 'source_error':
      return t('trust.reason.source_error');
    case 'manual':
      return t('trust.reason.manual');
    default:
      return t('trust.reason.other');
  }
}

function gapText(code: string): string {
  switch (code) {
    case 'identity.trade_name_en':
      return t('trust.gap.name_en');
    case 'identity.trade_name_ar':
      return t('trust.gap.name_ar');
    case 'identity.scientific_name':
      return t('trust.gap.scientific_name');
    case 'identity.manufacturer':
      return t('trust.gap.manufacturer');
    case 'identity.classification':
      return t('trust.gap.classification');
    case 'identity.dosage_form':
      return t('trust.gap.dosage_form');
    case 'identity.strength':
      return t('trust.gap.strength');
    case 'identity.country_code':
      return t('trust.gap.country');
    case 'ingredient':
      return t('trust.gap.ingredient');
    case 'barcode':
      return t('trust.gap.barcode');
    case 'price':
      return t('trust.gap.price');
    case 'packaging':
      return t('trust.gap.packaging');
    default:
      return t('trust.gap.other');
  }
}

function axisText(axis: string): string {
  switch (axis) {
    case 'identity':
      return t('trust.axis.identity');
    case 'ingredient':
      return t('trust.axis.ingredient');
    case 'barcode':
      return t('trust.axis.barcode');
    case 'price':
      return t('trust.axis.price');
    case 'packaging':
      return t('trust.axis.packaging');
    default:
      return t('trust.gap.other');
  }
}

/** The refusals this screen can meet, each with what to do about it.
 *
 * formatApiErrorMessage prefers the server's own sentence, which is English; on an
 * Arabic-first screen that is the wrong text, so a known refusal is translated from
 * its code first and anything unknown falls back to the shared formatter. */
function trustError(error: unknown): string {
  switch ((error as { code?: string } | null)?.code) {
    case 'E-CAT-011':
      return t('trust.err.decided');
    case 'E-CAT-012':
      return t('trust.err.still_held');
    case 'E-CAT-013':
      return t('trust.err.already_in_catalog');
    case 'E-CAT-014':
      return t('trust.err.no_match');
    case 'E-VAL-001':
      return t('trust.err.check_fields');
    default:
      return formatApiErrorMessage(error);
  }
}

const displayName = (row: { trade_name: string; trade_name_ar: string | null }) =>
  row.trade_name_ar?.trim() ? row.trade_name_ar : row.trade_name;

function DecisionCard({
  row,
  canDecide,
  onDone,
}: {
  row: HeldRow;
  canDecide: boolean;
  onDone: () => void;
}) {
  const [manufacturer, setManufacturer] = useState(row.manufacturer ?? '');
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState('');

  const decide = useMutation({
    mutationFn: (body: { decision: string; corrections?: Record<string, string>; note?: string }) =>
      apiFetch(`/api/v1/catalog/quarantine/${row.id}/decision`, {
        method: 'POST',
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      toast.success(t('trust.review.done'));
      onDone();
    },
    onError: (error: unknown) => {
      // The refusal that matters most: this row is a product already on the shelf.
      // The card below already says so in words, so the message just points there.
      toast.error(trustError(error));
    },
  });

  const title = row.trade_name_ar?.trim() || row.trade_name_en || t('trust.review.unnamed');

  return (
    <Card>
      <CardContent className="space-y-3 pt-4">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-base font-semibold">{title}</span>
          <Badge tone="warning">{reasonText(row.reason_code)}</Badge>
        </div>

        {row.trade_name_en && row.trade_name_ar ? (
          <p className="text-sm text-text-secondary">{row.trade_name_en}</p>
        ) : null}

        {row.existing_product ? (
          <p className="rounded-md bg-warning-soft p-3 text-sm text-text">
            {t('trust.review.already_in_catalog', { name: row.existing_product })}
          </p>
        ) : null}

        {!row.existing_product ? (
          <div className="space-y-1.5">
            <Label htmlFor={`maker-${row.id}`}>{t('trust.review.manufacturer_label')}</Label>
            <Input
              id={`maker-${row.id}`}
              value={manufacturer}
              onChange={(event) => setManufacturer(event.target.value)}
              placeholder={t('trust.review.manufacturer_hint')}
              disabled={!canDecide || decide.isPending}
            />
            <p className="text-xs text-muted-text">{t('trust.review.manufacturer_why')}</p>
          </div>
        ) : null}

        {rejecting ? (
          <div className="space-y-1.5">
            <Label htmlFor={`reason-${row.id}`}>{t('trust.review.reject_label')}</Label>
            <Input
              id={`reason-${row.id}`}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder={t('trust.review.reject_hint')}
              disabled={!canDecide || decide.isPending}
            />
          </div>
        ) : null}

        <div className="flex flex-wrap gap-2">
          {!rejecting && !row.existing_product ? (
            <Button
              type="button"
              disabled={!canDecide || decide.isPending || manufacturer.trim().length === 0}
              onClick={() =>
                decide.mutate({
                  decision: 'correct',
                  corrections: { manufacturer: manufacturer.trim() },
                })
              }
            >
              {t('trust.review.add_to_catalog')}
            </Button>
          ) : null}

          {!rejecting && row.existing_product ? (
            <Button
              type="button"
              disabled={!canDecide || decide.isPending}
              onClick={() => decide.mutate({ decision: 'same_product' })}
            >
              {t('trust.review.same_product')}
            </Button>
          ) : null}

          {!rejecting ? (
            <Button
              type="button"
              variant="outline"
              disabled={!canDecide || decide.isPending}
              onClick={() => setRejecting(true)}
            >
              {t('trust.review.reject')}
            </Button>
          ) : (
            <>
              <Button
                type="button"
                variant="danger"
                disabled={!canDecide || decide.isPending || reason.trim().length === 0}
                onClick={() => decide.mutate({ decision: 'reject', note: reason.trim() })}
              >
                {t('trust.review.reject_confirm')}
              </Button>
              <Button
                type="button"
                variant="ghost"
                disabled={decide.isPending}
                onClick={() => {
                  setRejecting(false);
                  setReason('');
                }}
              >
                {t('trust.cancel')}
              </Button>
            </>
          )}
        </div>

        {!canDecide ? (
          <p className="text-xs text-muted-text">{t('trust.review.needs_owner')}</p>
        ) : null}
      </CardContent>
    </Card>
  );
}

function ReviewTab({ canDecide }: { canDecide: boolean }) {
  const qc = useQueryClient();
  const held = useQuery({
    queryKey: ['catalog-quarantine', 'quarantined'],
    queryFn: () => apiFetch<HeldList>('/api/v1/catalog/quarantine?status=quarantined&limit=50'),
  });

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['catalog-quarantine'] });
    void qc.invalidateQueries({ queryKey: ['catalog-coverage'] });
  };

  const rows = held.data?.items ?? [];
  const heldCount = held.data?.counts.held ?? 0;

  return (
    <div className="space-y-4">
      <Card>
        <CardContent className="space-y-1 pt-4">
          <p className="text-lg font-semibold">
            {heldCount > 0
              ? t('trust.review.headline', { count: heldCount })
              : t('trust.review.headline_none')}
          </p>
          <p className="text-sm text-text-secondary">{t('trust.review.intro')}</p>
        </CardContent>
      </Card>

      <QueryState
        isLoading={held.isLoading}
        isError={held.isError}
        onRetry={() => void held.refetch()}
        isEmpty={rows.length === 0}
        emptyText={t('trust.review.empty')}
        errorText={trustError(held.error)}
        retryLabel={t('common.retry')}
      >
        <div className="space-y-3">
          {rows.map((row) => (
            <DecisionCard key={row.id} row={row} canDecide={canDecide} onDone={refresh} />
          ))}
        </div>
      </QueryState>
    </div>
  );
}

function CoverageTab() {
  const [onlyMissing, setOnlyMissing] = useState<string | null>(null);
  const summary = useQuery({
    queryKey: ['catalog-coverage', 'summary'],
    queryFn: () => apiFetch<CoverageSummary>('/api/v1/catalog/coverage'),
  });
  const items = useQuery({
    queryKey: ['catalog-coverage', 'items', onlyMissing],
    queryFn: () =>
      apiFetch<{ items: CoverageItem[]; total: number }>(
        `/api/v1/catalog/coverage/items?limit=50${onlyMissing ? `&missing=${encodeURIComponent(onlyMissing)}` : ''}`,
      ),
  });

  const data = summary.data;
  const list = items.data?.items ?? [];

  return (
    <div className="space-y-4">
      <QueryState
        isLoading={summary.isLoading}
        isError={summary.isError}
        onRetry={() => void summary.refetch()}
        isEmpty={!data}
        emptyText={t('trust.coverage.empty')}
        errorText={trustError(summary.error)}
        retryLabel={t('common.retry')}
      >
        {data ? (
          <div className="space-y-4">
            <Card>
              <CardContent className="grid gap-4 pt-4 sm:grid-cols-3">
                <div>
                  <p className="text-sm text-text-secondary">{t('trust.coverage.products')}</p>
                  <p className="text-2xl font-bold">{data.products}</p>
                </div>
                <div>
                  <p className="text-sm text-text-secondary">{t('trust.coverage.saleable')}</p>
                  <p className="text-2xl font-bold text-success">{data.saleable}</p>
                </div>
                <div>
                  <p className="text-sm text-text-secondary">{t('trust.coverage.not_saleable')}</p>
                  <p className="text-2xl font-bold text-danger">{data.not_saleable}</p>
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="space-y-2 pt-4">
                <p className="font-semibold">{t('trust.coverage.axes_title')}</p>
                {Object.entries(data.axes).map(([axis, value]) => (
                  <div
                    key={axis}
                    className="flex items-center justify-between gap-3 border-b border-border py-1.5 text-sm last:border-0"
                  >
                    <span>{axisText(axis)}</span>
                    <span className={value.missing > 0 ? 'text-danger' : 'text-success'}>
                      {value.missing > 0
                        ? t('trust.coverage.axis_missing', {
                            present: value.present,
                            missing: value.missing,
                          })
                        : t('trust.coverage.axis_all', { present: value.present })}
                    </span>
                  </div>
                ))}
              </CardContent>
            </Card>

            <Card>
              <CardContent className="space-y-2 pt-4">
                <p className="font-semibold">{t('trust.coverage.gaps_title')}</p>
                <p className="text-xs text-muted-text">{t('trust.coverage.gaps_hint')}</p>
                <div className="flex flex-wrap gap-2">
                  {data.gaps.map((gap) => (
                    <Button
                      key={gap.code}
                      type="button"
                      variant={onlyMissing === gap.code ? 'primary' : 'outline'}
                      size="sm"
                      onClick={() => setOnlyMissing(onlyMissing === gap.code ? null : gap.code)}
                    >
                      {t('trust.coverage.gap_chip', {
                        what: gapText(gap.code),
                        count: gap.products,
                      })}
                    </Button>
                  ))}
                </div>
              </CardContent>
            </Card>
          </div>
        ) : null}
      </QueryState>

      <QueryState
        isLoading={items.isLoading}
        isError={items.isError}
        onRetry={() => void items.refetch()}
        isEmpty={list.length === 0}
        emptyText={t('trust.coverage.items_empty')}
        errorText={trustError(items.error)}
        retryLabel={t('common.retry')}
      >
        <Card>
          <CardContent className="space-y-2 pt-4">
            <p className="font-semibold">
              {onlyMissing
                ? t('trust.coverage.items_filtered', { what: gapText(onlyMissing) })
                : t('trust.coverage.items_title')}
            </p>
            {list.map((item) => (
              <div
                key={item.medication_id}
                className="space-y-1 border-b border-border py-2 last:border-0"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{displayName(item)}</span>
                  {item.saleable ? (
                    <Badge tone="success">{t('trust.coverage.can_sell')}</Badge>
                  ) : (
                    <Badge tone="danger">{t('trust.coverage.cannot_sell')}</Badge>
                  )}
                  {item.saleable && !item.price_verified ? (
                    <Badge tone="warning">{t('trust.coverage.unconfirmed')}</Badge>
                  ) : null}
                </div>
                <p className="text-sm text-text-secondary">
                  {item.missing.length === 0
                    ? t('trust.coverage.nothing_missing')
                    : t('trust.coverage.missing_list', {
                        list: item.missing.map(gapText).join(listSeparator()),
                      })}
                </p>
              </div>
            ))}
          </CardContent>
        </Card>
      </QueryState>
    </div>
  );
}

export default function CatalogTrustPage() {
  const canDecide = useAuth((state) => state.hasPermission('catalog.approve'));
  const [tab, setTab] = useState<'review' | 'coverage'>('review');

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-bold">{t('trust.title')}</h1>
        <p className="text-sm text-text-secondary">{t('trust.subtitle')}</p>
      </div>
      <Tabs
        value={tab}
        onChange={setTab}
        items={[
          { value: 'review', label: t('trust.tab.review') },
          { value: 'coverage', label: t('trust.tab.coverage') },
        ]}
      />
      {tab === 'review' ? <ReviewTab canDecide={canDecide} /> : <CoverageTab />}
    </div>
  );
}
