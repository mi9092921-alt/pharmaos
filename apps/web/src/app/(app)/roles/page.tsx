'use client';

import { Button, Card, CardContent, Input, Label, Modal, PageHeader, Spinner } from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';

import { RequirePermission } from '@/components/require-permission';
import {
  cloneRole,
  compareRoles,
  createRole,
  deleteRole,
  listPermissionCatalog,
  listRoles,
  previewRolePermissions,
  updateRolePermissions,
  type ManagedRole,
  type PermissionCatalogEntry,
} from '@/lib/api';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { IAM_ACCESS } from '@/lib/iam-access';
import { useAuth } from '@/lib/auth-store';
import { toast } from '@/lib/toast-store';

export default function RolesPage() {
  return (
    <RequirePermission permission={[...IAM_ACCESS.rolesRead]}>
      <RolesPageContent />
    </RequirePermission>
  );
}

function RolesPageContent() {
  const qc = useQueryClient();
  const canManage = useAuth((s) => IAM_ACCESS.rolesManage.some((p) => s.hasPermission(p)));
  const [selectedRoleId, setSelectedRoleId] = useState<string | null>(null);
  const [permissionDraft, setPermissionDraft] = useState<Set<string>>(new Set());
  const [permissionSearch, setPermissionSearch] = useState('');
  const [showCreate, setShowCreate] = useState(false);
  const [newCode, setNewCode] = useState('');
  const [newName, setNewName] = useState('');
  const [newDescription, setNewDescription] = useState('');
  const [cloneTarget, setCloneTarget] = useState<ManagedRole | null>(null);
  const [cloneCode, setCloneCode] = useState('');
  const [cloneName, setCloneName] = useState('');
  const [cloneDescription, setCloneDescription] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<ManagedRole | null>(null);
  const [compareIds, setCompareIds] = useState<string[]>([]);
  const [preview, setPreview] = useState<{
    added: string[];
    removed: string[];
    affected_users: number;
  } | null>(null);

  const rolesQuery = useQuery({ queryKey: ['roles'], queryFn: listRoles });
  const permissionsQuery = useQuery({
    queryKey: ['permission-catalog'],
    queryFn: listPermissionCatalog,
  });
  const compareQuery = useQuery({
    queryKey: ['role-compare', compareIds],
    queryFn: () => compareRoles(compareIds),
    enabled: compareIds.length >= 2,
  });
  const selectedRole = rolesQuery.data?.find((role) => role.id === selectedRoleId) ?? null;
  const visiblePermissions = useMemo(() => {
    const search = permissionSearch.trim().toLowerCase();
    return (permissionsQuery.data ?? []).filter((permission) => {
      if (!search) return true;
      return [permission.code, permission.name_ar, permission.name_en]
        .filter(Boolean)
        .some((value) => value!.toLowerCase().includes(search));
    });
  }, [permissionSearch, permissionsQuery.data]);

  const saveMut = useMutation({
    mutationFn: () => updateRolePermissions(selectedRole!.id, [...permissionDraft]),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['roles'] });
      toast.success(t('roles.permissions_saved'));
    },
    onError: (error) => toast.error(formatApiErrorMessage(error)),
  });
  const createMut = useMutation({
    mutationFn: () =>
      createRole({
        code: newCode.trim(),
        name_ar: newName.trim(),
        description: newDescription.trim() || null,
      }),
    onSuccess: (role) => {
      qc.invalidateQueries({ queryKey: ['roles'] });
      setShowCreate(false);
      setNewCode('');
      setNewName('');
      setNewDescription('');
      selectRole(role);
      toast.success(t('roles.created'));
    },
    onError: (error) => toast.error(formatApiErrorMessage(error)),
  });
  const cloneMut = useMutation({
    mutationFn: () =>
      cloneRole({
        source_role_id: cloneTarget!.id,
        code: cloneCode.trim(),
        name_ar: cloneName.trim(),
        description: cloneDescription.trim() || null,
      }),
    onSuccess: (role) => {
      qc.invalidateQueries({ queryKey: ['roles'] });
      setCloneTarget(null);
      setCloneCode('');
      setCloneName('');
      setCloneDescription('');
      selectRole(role);
      toast.success(t('roles.created'));
    },
    onError: (error) => toast.error(formatApiErrorMessage(error)),
  });
  const deleteMut = useMutation({
    mutationFn: () => deleteRole(deleteTarget!.id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['roles'] });
      setDeleteTarget(null);
      setSelectedRoleId(null);
      toast.success(t('roles.deleted'));
    },
    onError: (error) => toast.error(formatApiErrorMessage(error)),
  });
  const previewMut = useMutation({
    mutationFn: () => previewRolePermissions(selectedRole!.id, [...permissionDraft]),
    onSuccess: (result) => setPreview(result),
    onError: (error) => toast.error(formatApiErrorMessage(error)),
  });

  const selectRole = (role: ManagedRole) => {
    setSelectedRoleId(role.id);
    setPermissionDraft(new Set(role.permissions));
    setPermissionSearch('');
    setPreview(null);
  };

  const openClone = (role: ManagedRole) => {
    setCloneTarget(role);
    setCloneCode(`${role.code}_copy`);
    setCloneName(`${role.name_ar} - ${t('roles.copy')}`);
    setCloneDescription(role.description ?? '');
  };

  const toggleCompare = (id: string) => {
    setCompareIds((current) =>
      current.includes(id) ? current.filter((value) => value !== id) : [...current, id].slice(-6),
    );
  };

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <PageHeader
        title={t('roles.title')}
        actions={
          canManage && <Button onClick={() => setShowCreate(true)}>{t('roles.create')}</Button>
        }
      />

      <div className="grid gap-6 lg:grid-cols-[minmax(15rem,22rem)_1fr]">
        <Card>
          <CardContent className="space-y-2 pt-6">
            {rolesQuery.isLoading ? (
              <div className="flex justify-center py-8">
                <Spinner />
              </div>
            ) : (
              (rolesQuery.data ?? []).map((role) => (
                <button
                  key={role.id}
                  type="button"
                  onClick={() => selectRole(role)}
                  className={`w-full rounded-[var(--radius-md)] border p-3 text-start transition-colors ${
                    selectedRoleId === role.id
                      ? 'border-primary-500 bg-primary-50'
                      : 'border-border hover:bg-surface'
                  }`}
                >
                  <p className="font-semibold text-text">
                    {role.is_system ? t(`role.${role.code}`) : role.name_ar}
                  </p>
                  <p className="text-xs text-muted-text">
                    {role.code} · {role.user_count} {t('roles.users')}
                  </p>
                </button>
              ))
            )}
          </CardContent>
        </Card>

        <Card>
          <CardContent className="space-y-4 pt-6">
            {!selectedRole ? (
              <p className="py-10 text-center text-sm text-muted-text">{t('roles.select_hint')}</p>
            ) : (
              <>
                <div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h2 className="text-lg font-semibold text-text">
                      {selectedRole.is_system
                        ? t(`role.${selectedRole.code}`)
                        : selectedRole.name_ar}
                    </h2>
                    <div className={canManage ? 'flex gap-2' : 'hidden'}>
                      <Button size="sm" variant="outline" onClick={() => openClone(selectedRole)}>
                        {t('roles.copy')}
                      </Button>
                      {!selectedRole.is_system && selectedRole.user_count === 0 && (
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={() => setDeleteTarget(selectedRole)}
                        >
                          {t('roles.delete')}
                        </Button>
                      )}
                    </div>
                  </div>
                  <p className="text-sm text-muted-text">
                    {selectedRole.is_system
                      ? t('roles.system_readonly')
                      : selectedRole.description || t('roles.custom_hint')}
                  </p>
                </div>
                <Input
                  value={permissionSearch}
                  onChange={(event) => setPermissionSearch(event.target.value)}
                  placeholder={t('roles.search')}
                  aria-label={t('roles.search')}
                />
                <div className="grid max-h-[55vh] gap-2 overflow-y-auto sm:grid-cols-2">
                  {visiblePermissions.map((permission) => (
                    <PermissionToggle
                      key={permission.code}
                      permission={permission}
                      checked={permissionDraft.has(permission.code)}
                      disabled={selectedRole.is_system || !canManage}
                      onChange={(checked) => {
                        setPermissionDraft((current) => {
                          const next = new Set(current);
                          if (checked) next.add(permission.code);
                          else next.delete(permission.code);
                          return next;
                        });
                      }}
                    />
                  ))}
                </div>
                {!selectedRole.is_system && canManage && (
                  <div className="space-y-3">
                    {preview && (
                      <div className="rounded-[var(--radius-md)] bg-surface p-3 text-sm">
                        <p className="font-semibold">{t('roles.preview_title')}</p>
                        <p>
                          {t('roles.preview_added')}: {preview.added.length}
                        </p>
                        <p>
                          {t('roles.preview_removed')}: {preview.removed.length}
                        </p>
                        <p>
                          {t('roles.preview_affected')}: {preview.affected_users}
                        </p>
                      </div>
                    )}
                    <div className="flex justify-end gap-2">
                      <Button
                        variant="outline"
                        disabled={previewMut.isPending}
                        onClick={() => previewMut.mutate()}
                      >
                        {t('roles.preview')}
                      </Button>
                      <Button disabled={saveMut.isPending} onClick={() => saveMut.mutate()}>
                        {saveMut.isPending ? t('roles.saving') : t('common.save')}
                      </Button>
                    </div>
                  </div>
                )}
              </>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardContent className="space-y-4 pt-6">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h2 className="font-semibold text-text">{t('roles.compare')}</h2>
              <p className="text-sm text-muted-text">{t('roles.compare_hint')}</p>
            </div>
            <span className="text-xs text-muted-text">{compareIds.length}/6</span>
          </div>
          <div className="flex flex-wrap gap-2">
            {(rolesQuery.data ?? []).map((role) => (
              <label
                key={role.id}
                className="flex items-center gap-2 rounded border border-border p-2 text-sm"
              >
                <input
                  type="checkbox"
                  checked={compareIds.includes(role.id)}
                  onChange={() => toggleCompare(role.id)}
                />
                {role.is_system ? t(`role.${role.code}`) : role.name_ar}
              </label>
            ))}
          </div>
          {compareQuery.data && (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[32rem] text-sm">
                <thead>
                  <tr className="border-b border-border">
                    <th className="p-2 text-start">{t('roles.permission')}</th>
                    {compareQuery.data.roles.map((role) => (
                      <th key={role.id} className="p-2 text-center">
                        {role.name_ar}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {compareQuery.data.permissions.map((permission) => (
                    <tr key={permission.code} className="border-b border-border/60">
                      <td className="p-2 font-mono text-xs">{permission.code}</td>
                      {compareQuery.data!.roles.map((role) => (
                        <td key={role.id} className="p-2 text-center">
                          {permission.grants[role.id] ? '✓' : '—'}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      <Modal open={showCreate} onClose={() => setShowCreate(false)} title={t('roles.create_title')}>
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            createMut.mutate();
          }}
        >
          <Field label={t('roles.code')}>
            <Input value={newCode} onChange={(event) => setNewCode(event.target.value)} required />
          </Field>
          <Field label={t('roles.name')}>
            <Input value={newName} onChange={(event) => setNewName(event.target.value)} required />
          </Field>
          <Field label={t('roles.description')}>
            <Input
              value={newDescription}
              onChange={(event) => setNewDescription(event.target.value)}
            />
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setShowCreate(false)}>
              {t('users.cancel')}
            </Button>
            <Button type="submit" disabled={createMut.isPending}>
              {createMut.isPending ? t('roles.creating') : t('roles.create')}
            </Button>
          </div>
        </form>
      </Modal>

      <Modal
        open={cloneTarget !== null}
        onClose={() => setCloneTarget(null)}
        title={t('roles.clone_title')}
      >
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            cloneMut.mutate();
          }}
        >
          <Field label={t('roles.code')}>
            <Input
              value={cloneCode}
              onChange={(event) => setCloneCode(event.target.value)}
              required
            />
          </Field>
          <Field label={t('roles.name')}>
            <Input
              value={cloneName}
              onChange={(event) => setCloneName(event.target.value)}
              required
            />
          </Field>
          <Field label={t('roles.description')}>
            <Input
              value={cloneDescription}
              onChange={(event) => setCloneDescription(event.target.value)}
            />
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setCloneTarget(null)}>
              {t('users.cancel')}
            </Button>
            <Button type="submit" disabled={cloneMut.isPending}>
              {cloneMut.isPending ? t('roles.creating') : t('roles.copy')}
            </Button>
          </div>
        </form>
      </Modal>

      <Modal
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        title={t('roles.delete')}
      >
        <div className="space-y-4">
          <p className="text-sm text-text-secondary">{t('roles.delete_confirm')}</p>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setDeleteTarget(null)}>
              {t('users.cancel')}
            </Button>
            <Button
              type="button"
              variant="danger"
              disabled={deleteMut.isPending}
              onClick={() => deleteMut.mutate()}
            >
              {t('roles.delete')}
            </Button>
          </div>
        </div>
      </Modal>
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

function PermissionToggle({
  permission,
  checked,
  disabled,
  onChange,
}: {
  permission: PermissionCatalogEntry;
  checked: boolean;
  disabled: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="flex items-center gap-3 rounded-[var(--radius-md)] border border-border/70 p-3">
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        className="h-4 w-4 accent-primary"
      />
      <span className="min-w-0">
        <span className="block truncate font-mono text-sm text-text">{permission.code}</span>
        <span className="block truncate text-xs text-muted-text">
          {permission.name_ar || permission.name_en || permission.code}
        </span>
      </span>
    </label>
  );
}
