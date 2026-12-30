'use client';

import {
  Badge,
  Button,
  Card,
  CardContent,
  DataTable,
  Input,
  Label,
  PageHeader,
  QueryState,
  SearchField,
  Select,
} from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { CatalogImportModal } from '@/components/catalog-import-modal';
import { MedicationEditor } from '@/components/medication-editor';
import { ApiRequestError, apiFetch, catalogExportUrl, listInventoryBranches } from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { toast } from '@/lib/toast-store';

interface Med {
  id: string;
  trade_name: string;
  trade_name_ar: string | null;
  scientific_name: string | null;
  manufacturer: string | null;
  requires_prescription: boolean;
  controlled_substance: boolean;
}

const EMPTY = { trade_name: '', trade_name_ar: '', scientific_name: '', manufacturer: '' };

export default function CatalogPage() {
  const qc = useQueryClient();
  const canAdd = useAuth((s) => s.hasPermission('inventory.add'));
  const canEdit = useAuth((s) => s.hasPermission('inventory.edit'));
  // استيراد/تصدير الكاتلوج — مالك النظام فقط (catalog.import / catalog.export)
  const canImport = useAuth((s) => s.hasPermission('catalog.import'));
  const canExport = useAuth((s) => s.hasPermission('catalog.export'));
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState(EMPTY);
  const [editId, setEditId] = useState<string | null>(null);
  const [showImport, setShowImport] = useState(false);
  const [exportBranch, setExportBranch] = useState(''); // '' = pure catalog
  // Pagination without an API change: request PAGE_SIZE+1 and treat the extra
  // row as a hasMore signal (the endpoint supports skip/limit+meta, but the
  // shared apiFetch only surfaces `data`).
  const PAGE_SIZE = 50;
  const [page, setPage] = useState(0);

  const medsQuery = useQuery({
    queryKey: ['medications', query, page],
    queryFn: () =>
      apiFetch<Med[]>(
        `/api/v1/medications?limit=${PAGE_SIZE + 1}&skip=${page * PAGE_SIZE}${
          query ? `&search=${encodeURIComponent(query)}` : ''
        }`,
      ),
  });
  const fetched = medsQuery.data ?? [];
  const meds = fetched.slice(0, PAGE_SIZE);
  const hasMore = fetched.length > PAGE_SIZE;

  const exportBranchesQuery = useQuery({
    queryKey: ['inv-branches'],
    queryFn: listInventoryBranches,
    enabled: canExport,
  });
  const exportBranches = exportBranchesQuery.data ?? [];

  const createMut = useMutation({
    mutationFn: () =>
      apiFetch<Med>('/api/v1/medications', { method: 'POST', body: JSON.stringify(form) }),
    onSuccess: () => {
      setShowForm(false);
      setForm(EMPTY);
      toast.success(t('catalog.created_ok'));
      qc.invalidateQueries({ queryKey: ['medications'] });
    },
    onError: (e) => toast.error(t(`errors.${e instanceof ApiRequestError ? e.code : 'E-SYS-001'}`)),
  });

  return (
    <div className="mx-auto max-w-[1600px] space-y-6">
      <PageHeader
        title={t('catalog.title')}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {/* استيراد/تصدير — تظهران لمالك النظام فقط عبر catalog.import/export */}
            {canExport && (
              <>
                <Select
                  className="h-9 w-52"
                  value={exportBranch}
                  onChange={(e) => setExportBranch(e.target.value)}
                  aria-label={t('catalog.export_branch')}
                >
                  <option value="">{t('catalog.export_all')}</option>
                  {exportBranches.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.name}
                    </option>
                  ))}
                </Select>
                <a
                  href={catalogExportUrl(exportBranch || undefined)}
                  className={
                    'rounded-[var(--radius-md)] border border-border px-3 py-2 text-sm font-medium ' +
                    'text-primary-600 hover:bg-primary-50'
                  }
                >
                  {t('catalog.export')} ↓
                </a>
              </>
            )}
            {canImport && (
              <Button variant="outline" onClick={() => setShowImport(true)}>
                {t('catalog.import')}
              </Button>
            )}
            {canAdd && (
              <Button onClick={() => setShowForm((v) => !v)}>
                {showForm ? t('users.cancel') : t('catalog.add')}
              </Button>
            )}
          </div>
        }
      />
      {canExport && exportBranches.length === 0 && (
        <p className="text-xs text-muted-text">{t('catalog.export_no_branch')}</p>
      )}

      {/* Arabic search — Enter submits; same normalization applied server-side */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setQuery(search.trim());
          setPage(0);
        }}
      >
        <SearchField
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder={t('catalog.search')}
          onClear={() => {
            setSearch('');
            setQuery('');
            setPage(0);
          }}
          autoFocus
        />
      </form>

      {showForm && (
        <Card>
          <CardContent className="pt-6">
            <form
              className="grid grid-cols-1 gap-4 sm:grid-cols-2"
              onSubmit={(e) => {
                e.preventDefault();
                createMut.mutate();
              }}
            >
              {(
                [
                  ['trade_name', t('catalog.trade_name'), true],
                  ['trade_name_ar', t('catalog.trade_name_ar'), false],
                  ['scientific_name', t('catalog.scientific_name'), false],
                  ['manufacturer', t('catalog.manufacturer'), false],
                ] as const
              ).map(([key, label, required]) => (
                <div key={key} className="flex flex-col gap-1.5">
                  <Label>{label}</Label>
                  <Input
                    value={form[key]}
                    required={required}
                    onChange={(e) => setForm({ ...form, [key]: e.target.value })}
                  />
                </div>
              ))}
              <div className="flex items-end">
                <Button type="submit" disabled={createMut.isPending}>
                  {createMut.isPending ? t('users.creating') : t('users.create')}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardContent className="pt-6">
          <QueryState
            isLoading={medsQuery.isLoading}
            isError={medsQuery.isError}
            onRetry={() => void medsQuery.refetch()}
            errorText={medsQuery.error ? formatApiErrorMessage(medsQuery.error) : ''}
            retryLabel={t('common.retry')}
            isEmpty={meds.length === 0}
            emptyText={t('catalog.empty')}
          >
            <DataTable
              dense
              rows={meds}
              getRowKey={(medication) => medication.id}
              empty={t('catalog.empty')}
              columns={[
                {
                  key: 'trade_name_ar',
                  header: t('catalog.trade_name_ar'),
                  cell: (medication) => (
                    <span className="font-medium text-text">{medication.trade_name_ar ?? '—'}</span>
                  ),
                },
                {
                  key: 'trade_name',
                  header: t('catalog.trade_name'),
                  cell: (medication) => medication.trade_name,
                },
                {
                  key: 'scientific_name',
                  header: t('catalog.scientific_name'),
                  cell: (medication) => medication.scientific_name ?? '—',
                },
                {
                  key: 'manufacturer',
                  header: t('catalog.manufacturer'),
                  cell: (medication) => medication.manufacturer ?? '—',
                },
                {
                  key: 'controls',
                  header: '',
                  cell: (medication) => (
                    <div className="flex flex-wrap gap-1">
                      {medication.controlled_substance && (
                        <Badge tone="danger">{t('catalog.controlled')}</Badge>
                      )}
                      {medication.requires_prescription && (
                        <Badge tone="warning">{t('catalog.requires_prescription')}</Badge>
                      )}
                    </div>
                  ),
                },
                {
                  key: 'actions',
                  header: t('catalog.actions'),
                  cell: (medication) =>
                    canEdit ? (
                      <Button size="sm" variant="outline" onClick={() => setEditId(medication.id)}>
                        {t('catalog.edit')}
                      </Button>
                    ) : null,
                },
              ]}
            />
          </QueryState>
          <div className="flex items-center justify-between pt-3 text-sm text-text-secondary">
            <span>{t('catalog.showing_first').replace('{n}', String(PAGE_SIZE))}</span>
            <span className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={page === 0 || medsQuery.isLoading}
                onClick={() => setPage((pg) => Math.max(0, pg - 1))}
              >
                {t('catalog.prev')}
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={!hasMore || medsQuery.isLoading}
                onClick={() => setPage((pg) => pg + 1)}
              >
                {t('catalog.next')}
              </Button>
            </span>
          </div>
        </CardContent>
      </Card>

      {editId && <MedicationEditor medId={editId} open onClose={() => setEditId(null)} />}
      {canImport && <CatalogImportModal open={showImport} onClose={() => setShowImport(false)} />}
    </div>
  );
}
