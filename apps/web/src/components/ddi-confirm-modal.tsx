'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { Badge, Button, Input } from '@pharmaos/ui';
import {
  acknowledgeDdiFast,
  ApiRequestError,
  type DdiCheckResult,
  type DdiInteractionAlert,
  listDdiOverrideReasons,
  reverifyDdiAck,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { getLocale, t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';

const SEVERITY_RANK: Record<string, number> = {
  minor: 1,
  low: 1,
  moderate: 2,
  major: 3,
  high: 3,
  contraindicated: 4,
};

function normalizeSeverity(
  severity: string | null | undefined,
): 'contraindicated' | 'major' | 'moderate' | 'minor' {
  const val = (severity ?? '').trim().toLowerCase();
  if (val === 'contraindicated') return 'contraindicated';
  if (val === 'major' || val === 'high') return 'major';
  if (val === 'minor' || val === 'low') return 'minor';
  return 'moderate';
}

function severityBadgeTone(
  sev: ReturnType<typeof normalizeSeverity>,
): 'danger' | 'warning' | 'neutral' {
  if (sev === 'contraindicated' || sev === 'major') return 'danger';
  if (sev === 'moderate') return 'warning';
  return 'neutral';
}

function errCode(e: unknown): string {
  return e instanceof ApiRequestError ? e.code : 'unexpected';
}

function unidentifiedReasonLabel(reason: string): string {
  if (reason === 'ingredient_mapping_missing') return t('pos.ddi_reason_mapping_missing');
  if (reason === 'ingredient_not_in_catalog') return t('pos.ddi_reason_not_in_catalog');
  if (reason === 'dataset_directory_not_configured') return t('pos.ddi_reason_dataset_missing');
  return reason;
}

export function DdiConfirmModal({
  branchId,
  result,
  medNamesById,
  onCancel,
  onAcknowledged,
}: {
  branchId: string;
  result: DdiCheckResult;
  medNamesById?: Record<string, string>;
  onCancel: () => void;
  onAcknowledged: (token: string) => void;
}) {
  const locale = getLocale();
  const hasAckPerm = useAuth((s) => s.hasPermission('ddi.acknowledge'));
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);

  const [reasonByPair, setReasonByPair] = useState<Record<string, string>>({});
  const [delegateUsername, setDelegateUsername] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const reasonsQuery = useQuery({
    queryKey: ['ddi-override-reasons'],
    queryFn: listDdiOverrideReasons,
  });
  const reasons = reasonsQuery.data?.reasons ?? [];

  const alerts = result.alerts;
  const highestSev = useMemo(() => {
    let best: ReturnType<typeof normalizeSeverity> | null = null;
    let bestRank = 0;
    for (const alert of alerts) {
      const norm = normalizeSeverity(alert.severity);
      const rank = SEVERITY_RANK[norm] ?? 2;
      if (rank > bestRank) {
        bestRank = rank;
        best = norm;
      }
    }
    return best;
  }, [alerts]);

  const needsReason = highestSev === 'major' || highestSev === 'contraindicated';
  const needsReauth = needsReason || (highestSev === 'moderate' && !hasAckPerm);

  useEffect(() => {
    cancelBtnRef.current?.focus();
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onCancel();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onCancel]);

  const pairKey = (alert: DdiInteractionAlert, idx: number) =>
    alert.interaction_id ?? `${alert.ingredient_a}:${alert.ingredient_b}:${idx}`;

  const handleConfirm = async () => {
    if (!result.check_hash || submitting) return;

    if (needsReason) {
      const missing = alerts.some((alert, idx) => {
        const norm = normalizeSeverity(alert.severity);
        if (norm !== 'major' && norm !== 'contraindicated') return false;
        return !reasonByPair[pairKey(alert, idx)];
      });
      if (missing) {
        toast.error(t('pos.ddi_reason_required'));
        return;
      }
    }

    if (needsReauth && !password.trim()) {
      toast.error(t('pos.ddi_reauth_password_required'));
      return;
    }

    const decisions = alerts.map((alert, idx) => ({
      interaction_id: alert.interaction_id,
      ingredient_a: alert.ingredient_a,
      ingredient_b: alert.ingredient_b,
      severity: normalizeSeverity(alert.severity),
      reason_code: reasonByPair[pairKey(alert, idx)] ?? null,
    }));

    const fingerprintKind = result.all_ingredients_identified ? 'full_check' : 'basket_only';
    setSubmitting(true);
    try {
      const ack = needsReauth
        ? await reverifyDdiAck({
            branch_id: branchId,
            target_username: delegateUsername.trim() || undefined,
            password,
            fingerprint_kind: fingerprintKind,
            fingerprint: result.check_hash,
            kind: 'alerts_ack',
            decisions,
            dataset_version: result.dataset_version,
          })
        : await acknowledgeDdiFast({
            branch_id: branchId,
            fingerprint_kind: fingerprintKind,
            fingerprint: result.check_hash,
            kind: alerts.length > 0 ? 'alerts_ack' : 'check_skipped',
            highest_severity: highestSev,
            decisions,
            dataset_version: result.dataset_version,
          });
      toast.success(t('pos.ddi_ack_saved'));
      onAcknowledged(ack.token);
    } catch (e) {
      toast.error(t(`errors.${errCode(e)}`));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="ddi-modal-title"
    >
      <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-[var(--radius-lg)] border border-border bg-surface-elevated p-6 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
          <h2 id="ddi-modal-title" className="text-lg font-bold text-text">
            {t('pos.ddi_modal_title')}
          </h2>
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-text">
            {result.dataset_version && <Badge tone="neutral">v{result.dataset_version}</Badge>}
            <span>{t('pos.ddi_basket_only_label')}</span>
          </div>
        </div>

        {!result.check_completed && (
          <div className="mt-3 rounded-[var(--radius-md)] border border-warning-border bg-warning-soft p-3 text-xs text-warning-text">
            {t('pos.ddi_check_failed_banner')}
          </div>
        )}

        {result.unidentified.length > 0 && (
          <div className="mt-3 rounded-[var(--radius-md)] border border-warning-border bg-warning-soft p-3 text-xs text-warning-text">
            <div className="font-semibold">{t('pos.ddi_unidentified_banner')}</div>
            <ul className="mt-1.5 list-disc space-y-1 ps-4">
              {result.unidentified.map((u, idx) => {
                const label =
                  u.name ??
                  (u.kind === 'medication' ? medNamesById?.[u.id] : undefined) ??
                  (u.id || u.kind);
                return (
                  <li key={`${u.kind}:${u.id}:${idx}`}>
                    <span className="font-semibold">{label}</span>
                    {' — '}
                    <span>{unidentifiedReasonLabel(u.reason)}</span>
                  </li>
                );
              })}
            </ul>
            <p className="mt-2 text-[11px] text-warning-text">{t('pos.ddi_unidentified_hint')}</p>
          </div>
        )}

        <div className="mt-4 space-y-3">
          {alerts.map((alert, idx) => {
            const sev = normalizeSeverity(alert.severity);
            const key = pairKey(alert, idx);
            const requiresPairReason = sev === 'major' || sev === 'contraindicated';
            return (
              <div
                key={key}
                className="rounded-[var(--radius-md)] border border-border bg-surface p-4 text-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-semibold text-text">
                    {alert.ingredient_a_name ?? alert.ingredient_a} ×{' '}
                    {alert.ingredient_b_name ?? alert.ingredient_b}
                  </div>
                  <Badge tone={severityBadgeTone(sev)}>{t(`pos.ddi_severity_${sev}`)}</Badge>
                </div>

                {alert.clinical_effect && <p className="mt-2 text-text">{alert.clinical_effect}</p>}
                {alert.mechanism && (
                  <p className="mt-1 text-xs text-text-secondary">
                    <span className="font-semibold">{t('pos.ddi_mechanism')}: </span>
                    {alert.mechanism}
                  </p>
                )}
                {alert.management && (
                  <p className="mt-1 text-xs text-text-secondary">
                    <span className="font-semibold">{t('pos.ddi_management')}: </span>
                    {alert.management}
                  </p>
                )}
                <div className="mt-2 flex flex-wrap gap-3 text-[11px] text-muted-text">
                  <span>
                    {t('pos.ddi_source')}: {alert.evidence_type ?? 'label'}{' '}
                    {alert.source_section ? `§${alert.source_section}` : ''}
                  </span>
                  {alert.source_document_id && (
                    <span className="font-mono">{alert.source_document_id}</span>
                  )}
                </div>

                {requiresPairReason && (
                  <div className="mt-3">
                    <label className="mb-1 block text-xs font-medium text-text-secondary">
                      {t('pos.ddi_reason_label')} *
                    </label>
                    <select
                      className="w-full rounded-[var(--radius-md)] border border-border bg-surface-elevated px-3 py-2 text-sm"
                      value={reasonByPair[key] ?? ''}
                      onChange={(e) =>
                        setReasonByPair((prev) => ({ ...prev, [key]: e.target.value }))
                      }
                    >
                      <option value="">{t('pos.ddi_reason_placeholder')}</option>
                      {reasons.map((r) => (
                        <option key={r.code} value={r.code}>
                          {locale === 'ar' ? r.label_ar : r.label_en}
                        </option>
                      ))}
                    </select>
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {alerts.length === 0 && result.review_required.length > 0 && (
          <div className="mt-4 space-y-2">
            <div className="text-xs font-semibold text-text-secondary">
              {t('pos.ddi_review_candidates_title')}
            </div>
            {result.review_required.map((item, idx) => (
              <div
                key={`rev:${item.interaction_id ?? idx}`}
                className="rounded-[var(--radius-md)] border border-border bg-surface p-3 text-xs"
              >
                <div className="font-semibold text-text">
                  {item.ingredient_a_name ?? item.ingredient_a} ×{' '}
                  {item.ingredient_b_name ?? item.ingredient_b}
                </div>
                {item.clinical_effect && (
                  <p className="mt-1 text-text-secondary">{item.clinical_effect}</p>
                )}
              </div>
            ))}
          </div>
        )}

        {needsReauth && (
          <div className="mt-4 space-y-3 rounded-[var(--radius-md)] border border-danger-border bg-danger-soft/50 p-4">
            <div className="text-sm font-semibold text-danger-text">
              {t('pos.ddi_reauth_title')}
            </div>
            {!hasAckPerm && (
              <div>
                <label className="mb-1 block text-xs text-text-secondary">
                  {t('pos.ddi_reauth_delegate_user')}
                </label>
                <Input
                  value={delegateUsername}
                  onChange={(e) => setDelegateUsername(e.target.value)}
                  placeholder="pharmacist"
                />
              </div>
            )}
            <div>
              <label className="mb-1 block text-xs text-text-secondary">
                {t('pos.ddi_reauth_password')} *
              </label>
              <Input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    void handleConfirm();
                  }
                }}
              />
            </div>
          </div>
        )}

        <div className="mt-6 flex flex-wrap justify-end gap-2">
          <Button
            ref={cancelBtnRef}
            type="button"
            variant="outline"
            onClick={onCancel}
            disabled={submitting}
          >
            {alerts.length > 0 ? t('po.cancel') : t('catalog.close')}
          </Button>
          {alerts.length > 0 && (
            <Button
              type="button"
              variant={needsReason ? 'danger' : 'primary'}
              onClick={() => void handleConfirm()}
              disabled={submitting || !result.check_hash}
            >
              {t('pos.ddi_confirm_ack')}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
