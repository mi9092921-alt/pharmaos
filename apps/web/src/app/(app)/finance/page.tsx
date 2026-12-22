'use client';

import {
  QueryState,
  Badge,
  Button,
  Card,
  CardContent,
  ConfirmDialog,
  Input,
  Label,
  Modal,
  Select,
  Spinner,
  Tabs,
} from '@pharmaos/ui';

import { DateInput } from '@/components/date-input';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import {
  ApiRequestError,
  createExpense,
  createExpenseCategory,
  deleteExpense,
  type ExpenseCategory,
  type ExpensePaymentMethod,
  type ExpenseRow,
  listExpenseCategories,
  listExpenses,
  listInventoryBranches,
  updateExpense,
  updateExpenseCategory,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { formatDate, formatMoney } from '@/lib/format';
import { toast } from '@/lib/toast-store';

const errCode = (e: unknown) => (e instanceof ApiRequestError ? e.code : 'E-SYS-001');

/** Arabic-only failure text: a known code gets its sentence, anything else a
 * plain instruction — never a raw code or an English server message. */
function errorText(code: string | null): string {
  if (!code) return '';
  const localized = t(`errors.${code}`);
  return localized === `errors.${code}` ? t('finance.generic_error') : localized;
}

const onErr = (e: unknown) => toast.error(errorText(errCode(e)));

const PAYMENT_METHODS: ExpensePaymentMethod[] = ['cash', 'card', 'bank_transfer'];

export default function FinancePage() {
  const [tab, setTab] = useState<'expenses' | 'categories'>('expenses');

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <h1 className="text-2xl font-bold text-text">{t('finance.title')}</h1>

      <Tabs
        value={tab}
        onChange={setTab}
        items={[
          { value: 'expenses', label: t('finance.tab_expenses') },
          { value: 'categories', label: t('finance.tab_categories') },
        ]}
      />

      {tab === 'expenses' ? <ExpensesTab /> : <CategoriesTab />}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label>{label}</Label>
      {children}
    </div>
  );
}

// ================================ Expenses ================================

function ExpensesTab() {
  const canManage = useAuth((s) => s.hasPermission('finance.expenses'));
  const qc = useQueryClient();

  const [branchId, setBranchId] = useState('');
  const [categoryFilter, setCategoryFilter] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [showCreate, setShowCreate] = useState(false);
  const [editTarget, setEditTarget] = useState<ExpenseRow | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ExpenseRow | null>(null);

  const branchesQuery = useQuery({ queryKey: ['inv-branches'], queryFn: listInventoryBranches });
  const branches = branchesQuery.data ?? [];
  useEffect(() => {
    const first = branches[0];
    if (!branchId && first) setBranchId(first.id);
  }, [branches, branchId]);

  const categoriesQuery = useQuery({
    queryKey: ['expense-categories', true],
    queryFn: () => listExpenseCategories({ activeOnly: true }),
  });
  const categories = categoriesQuery.data ?? [];

  const listQuery = useQuery({
    queryKey: ['expenses', branchId, categoryFilter, dateFrom, dateTo],
    queryFn: () =>
      listExpenses(branchId, {
        categoryId: categoryFilter || undefined,
        dateFrom: dateFrom || undefined,
        dateTo: dateTo || undefined,
      }),
    enabled: !!branchId,
  });
  const rows = listQuery.data ?? [];
  const total = rows.reduce((sum, r) => sum + Number(r.amount), 0);
  const currency = rows[0]?.currency_code ?? branches.find((b) => b.id === branchId)?.currency_code;

  const invalidate = () => qc.invalidateQueries({ queryKey: ['expenses', branchId] });

  const deleteMut = useMutation({
    mutationFn: (id: string) => deleteExpense(id),
    onSuccess: () => {
      invalidate();
      toast.success(t('finance.expense_deleted_ok'));
    },
    onError: onErr,
  });

  const clearFilters = () => {
    setCategoryFilter('');
    setDateFrom('');
    setDateTo('');
  };

  if (branchesQuery.isLoading) {
    return (
      <div className="flex justify-center py-16">
        <Spinner />
      </div>
    );
  }
  if (branches.length === 0) {
    return <p className="py-10 text-center text-muted-text">{t('finance.no_branch')}</p>;
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-wrap items-end gap-3">
          <div className="space-y-1">
            <Label className="text-xs">{t('inventory.branch')}</Label>
            <Select value={branchId} onChange={(e) => setBranchId(e.target.value)}>
              {branches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </Select>
          </div>
          <div className="space-y-1">
            <Label className="text-xs">{t('finance.category')}</Label>
            <Select
              className="h-9 w-44"
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
            >
              <option value="">{t('finance.category_filter_all')}</option>
              {categories.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name_ar}
                </option>
              ))}
            </Select>
          </div>
          <div className="space-y-1">
            <Label className="text-xs">{t('finance.date_from')}</Label>
            <DateInput
              className="h-9"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              aria-label={t('finance.date_from')}
            />
          </div>
          <div className="space-y-1">
            <Label className="text-xs">{t('finance.date_to')}</Label>
            <DateInput
              className="h-9"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              aria-label={t('finance.date_to')}
            />
          </div>
          {(categoryFilter || dateFrom || dateTo) && (
            <Button size="sm" variant="ghost" onClick={clearFilters}>
              {t('finance.clear_filters')}
            </Button>
          )}
        </div>
        {canManage && (
          <div className="flex flex-col items-end gap-1">
            <Button
              onClick={() => setShowCreate(true)}
              disabled={categories.length === 0 && !categoriesQuery.isLoading}
            >
              {t('finance.add_expense')}
            </Button>
            {categories.length === 0 && !categoriesQuery.isLoading && (
              <p className="max-w-xs text-end text-xs text-warning">
                {t('finance.no_active_categories')}
              </p>
            )}
          </div>
        )}
      </div>

      <Card>
        <CardContent className="pt-6">
          <QueryState
            isLoading={listQuery.isLoading}
            isError={listQuery.isError}
            onRetry={() => void listQuery.refetch()}
            errorText={listQuery.error ? formatApiErrorMessage(listQuery.error) : ''}
            retryLabel={t('common.retry')}
            isEmpty={rows.length === 0}
            emptyText={canManage ? t('finance.expenses_empty_action') : t('finance.expenses_empty')}
          >
            <>
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border text-xs text-muted-text">
                    <th className="p-2 text-start">{t('finance.date')}</th>
                    <th className="p-2 text-start">{t('finance.category')}</th>
                    <th className="p-2 text-start">{t('finance.description')}</th>
                    <th className="p-2 text-start">{t('finance.payment_method')}</th>
                    <th className="p-2 text-start">{t('finance.amount')}</th>
                    <th className="p-2 text-start"></th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id} className="border-b border-border/60">
                      <td className="p-2 text-xs text-muted-text">{formatDate(r.expense_date)}</td>
                      <td className="p-2 font-medium text-text">{r.category_name_ar}</td>
                      <td className="p-2 text-text-secondary">{r.description ?? '—'}</td>
                      <td className="p-2">
                        <Badge tone="neutral">{t(`finance.method_${r.payment_method}`)}</Badge>
                      </td>
                      <td className="p-2 tabular-nums font-semibold text-text">
                        {formatMoney(r.amount, r.currency_code)}
                      </td>
                      <td className="flex flex-wrap justify-end gap-2 p-2">
                        {canManage && (
                          <>
                            <Button size="sm" variant="outline" onClick={() => setEditTarget(r)}>
                              {t('finance.edit')}
                            </Button>
                            <Button
                              size="sm"
                              variant="danger"
                              disabled={deleteMut.isPending}
                              onClick={() => setDeleteTarget(r)}
                            >
                              {t('finance.delete')}
                            </Button>
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="mt-3 flex justify-end border-t border-border pt-3 text-sm font-bold text-text">
                {t('finance.total')}:{' '}
                <span className="ms-1 tabular-nums">{formatMoney(total, currency ?? 'EGP')}</span>
              </div>
            </>
          </QueryState>
        </CardContent>
      </Card>

      {showCreate && (
        <ExpenseFormModal
          target="new"
          branchId={branchId}
          categories={categories}
          onClose={() => setShowCreate(false)}
          onSaved={() => {
            setShowCreate(false);
            invalidate();
            toast.success(t('finance.expense_created_ok'));
          }}
        />
      )}

      <ConfirmDialog
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (deleteTarget) deleteMut.mutate(deleteTarget.id);
          setDeleteTarget(null);
        }}
        pending={deleteMut.isPending}
        title={t('finance.delete')}
        message={t('confirm.delete_expense.body')
          .replace('{amount}', deleteTarget?.amount ?? '')
          .replace('{desc}', deleteTarget?.description ?? t('finance.expenses_empty'))}
        confirmLabel={t('finance.delete')}
        cancelLabel={t('users.cancel')}
      />
      {editTarget && (
        <ExpenseFormModal
          target={editTarget}
          branchId={branchId}
          categories={categories}
          onClose={() => setEditTarget(null)}
          onSaved={() => {
            setEditTarget(null);
            invalidate();
            toast.success(t('finance.expense_updated_ok'));
          }}
        />
      )}
    </div>
  );
}

function ExpenseFormModal({
  target,
  branchId,
  categories,
  onClose,
  onSaved,
}: {
  target: ExpenseRow | 'new';
  branchId: string;
  categories: ExpenseCategory[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const isNew = target === 'new';
  const [categoryId, setCategoryId] = useState(
    isNew ? (categories[0]?.id ?? '') : target.expense_category_id,
  );
  const [amount, setAmount] = useState(isNew ? '' : target.amount);
  const [date, setDate] = useState(
    isNew ? new Date().toISOString().slice(0, 10) : target.expense_date,
  );
  const [description, setDescription] = useState(isNew ? '' : (target.description ?? ''));
  const [method, setMethod] = useState<ExpensePaymentMethod>(
    isNew ? 'cash' : target.payment_method,
  );
  const [error, setError] = useState<string | null>(null);

  const mut = useMutation({
    mutationFn: () => {
      const body = {
        expense_category_id: categoryId,
        amount,
        expense_date: date,
        description: description.trim() || null,
        payment_method: method,
      };
      return isNew
        ? createExpense({ branch_id: branchId, ...body })
        : updateExpense(target.id, body);
    },
    onSuccess: onSaved,
    onError: (e) => setError(errCode(e)),
  });

  const canSubmit = categoryId !== '' && Number(amount) > 0 && date !== '';

  return (
    <Modal
      open
      onClose={onClose}
      title={t(isNew ? 'finance.create_expense_title' : 'finance.edit_expense_title')}
      className="max-w-lg"
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (canSubmit) {
            setError(null);
            mut.mutate();
          }
        }}
      >
        <Field label={t('finance.category')}>
          <Select value={categoryId} onChange={(e) => setCategoryId(e.target.value)} autoFocus>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name_ar}
              </option>
            ))}
          </Select>
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label={t('finance.amount')}>
            <Input
              inputMode="decimal"
              placeholder={t('finance.amount_placeholder')}
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
            />
          </Field>
          <Field label={t('finance.date')}>
            <DateInput
              value={date}
              onChange={(e) => setDate(e.target.value)}
              aria-label={t('finance.date')}
            />
          </Field>
        </div>
        <Field label={t('finance.payment_method')}>
          <Select
            value={method}
            onChange={(e) => setMethod(e.target.value as ExpensePaymentMethod)}
          >
            {PAYMENT_METHODS.map((m) => (
              <option key={m} value={m}>
                {t(`finance.method_${m}`)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t('finance.description')}>
          <Input value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>

        {error && (
          <p role="alert" className="text-sm text-danger">
            {errorText(error)}
          </p>
        )}
        <div className="flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
          {!canSubmit && (
            <p className="me-auto text-xs text-warning">{t('finance.expense_need_amount')}</p>
          )}
          <Button type="button" variant="outline" onClick={onClose}>
            {t('users.cancel')}
          </Button>
          <Button type="submit" disabled={!canSubmit || mut.isPending}>
            {mut.isPending ? t('finance.creating') : t('finance.save')}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

// ================================ Categories ================================

function CategoriesTab() {
  const canManage = useAuth((s) => s.hasPermission('finance.expenses'));
  const qc = useQueryClient();
  const [activeOnly, setActiveOnly] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const [editTarget, setEditTarget] = useState<ExpenseCategory | null>(null);

  const listQuery = useQuery({
    queryKey: ['expense-categories', activeOnly],
    queryFn: () => listExpenseCategories({ activeOnly }),
  });
  const rows = listQuery.data ?? [];

  const invalidate = () => qc.invalidateQueries({ queryKey: ['expense-categories'] });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <label className="flex cursor-pointer items-center gap-2 text-sm text-text-secondary">
          <input
            type="checkbox"
            checked={activeOnly}
            onChange={(e) => setActiveOnly(e.target.checked)}
          />
          {t('finance.active_only')}
        </label>
        {canManage && (
          <Button onClick={() => setShowCreate(true)}>{t('finance.add_category')}</Button>
        )}
      </div>

      <Card>
        <CardContent className="pt-6">
          {listQuery.isLoading ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : rows.length === 0 ? (
            <div className="py-6 text-center">
              <p className="text-sm font-medium text-text-secondary">
                {t('finance.categories_empty')}
              </p>
              <p className="mt-1 text-sm text-muted-text">
                {canManage
                  ? t('finance.categories_empty_hint')
                  : t('finance.categories_empty_view')}
              </p>
            </div>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-muted-text">
                  <th className="p-2 text-start">{t('finance.category_name_ar')}</th>
                  <th className="p-2 text-start">{t('finance.category_name_en')}</th>
                  <th className="p-2 text-start">{t('finance.status')}</th>
                  <th className="p-2 text-start"></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((c) => (
                  <tr key={c.id} className="border-b border-border/60">
                    <td className="p-2 font-medium text-text">{c.name_ar}</td>
                    <td className="p-2 text-text-secondary">{c.name_en ?? '—'}</td>
                    <td className="p-2">
                      <Badge tone={c.is_active ? 'success' : 'neutral'}>
                        {c.is_active ? t('finance.active') : t('finance.inactive')}
                      </Badge>
                    </td>
                    <td className="p-2 text-end">
                      {canManage && (
                        <Button size="sm" variant="outline" onClick={() => setEditTarget(c)}>
                          {t('finance.edit')}
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>

      {showCreate && (
        <CategoryFormModal
          target="new"
          onClose={() => setShowCreate(false)}
          onSaved={() => {
            setShowCreate(false);
            invalidate();
            toast.success(t('finance.category_created_ok'));
          }}
        />
      )}
      {editTarget && (
        <CategoryFormModal
          target={editTarget}
          onClose={() => setEditTarget(null)}
          onSaved={() => {
            setEditTarget(null);
            invalidate();
            toast.success(t('finance.category_updated_ok'));
          }}
        />
      )}
    </div>
  );
}

function CategoryFormModal({
  target,
  onClose,
  onSaved,
}: {
  target: ExpenseCategory | 'new';
  onClose: () => void;
  onSaved: () => void;
}) {
  const isNew = target === 'new';
  const [nameAr, setNameAr] = useState(isNew ? '' : target.name_ar);
  const [nameEn, setNameEn] = useState(isNew ? '' : (target.name_en ?? ''));
  const [isActive, setIsActive] = useState(isNew ? true : target.is_active);
  const [error, setError] = useState<string | null>(null);

  const mut = useMutation({
    mutationFn: () =>
      isNew
        ? createExpenseCategory({ name_ar: nameAr.trim(), name_en: nameEn.trim() || null })
        : updateExpenseCategory(target.id, {
            name_ar: nameAr.trim(),
            name_en: nameEn.trim() || null,
            is_active: isActive,
          }),
    onSuccess: onSaved,
    onError: (e) => setError(errCode(e)),
  });

  return (
    <Modal
      open
      onClose={onClose}
      title={t(isNew ? 'finance.create_category_title' : 'finance.edit_category_title')}
      className="max-w-md"
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (nameAr.trim()) {
            setError(null);
            mut.mutate();
          }
        }}
      >
        <Field label={t('finance.category_name_ar')}>
          <Input value={nameAr} onChange={(e) => setNameAr(e.target.value)} autoFocus required />
        </Field>
        <Field label={t('finance.category_name_en')}>
          <Input value={nameEn} onChange={(e) => setNameEn(e.target.value)} />
        </Field>
        {!isNew && (
          <label className="flex cursor-pointer items-center gap-2 text-sm text-text-secondary">
            <input
              type="checkbox"
              checked={isActive}
              onChange={(e) => setIsActive(e.target.checked)}
            />
            {t('finance.active')}
          </label>
        )}

        {error && (
          <p role="alert" className="text-sm text-danger">
            {errorText(error)}
          </p>
        )}
        <div className="flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
          {!nameAr.trim() && (
            <p className="me-auto text-xs text-warning">{t('finance.category_need_name')}</p>
          )}
          <Button type="button" variant="outline" onClick={onClose}>
            {t('users.cancel')}
          </Button>
          <Button type="submit" disabled={!nameAr.trim() || mut.isPending}>
            {mut.isPending ? t('finance.saving') : t('finance.save')}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
