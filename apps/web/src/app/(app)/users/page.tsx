'use client';

import { SystemRole } from '@pharmaos/shared';
import {
  ConfirmDialog,
  Badge,
  Button,
  Card,
  CardContent,
  Input,
  Label,
  Modal,
  PageHeader,
  Select,
  Spinner,
} from '@pharmaos/ui';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { RequirePermission } from '@/components/require-permission';
import {
  changeUserRole,
  createUser,
  deleteUser,
  getUserAccess,
  listRoles,
  listUsers,
  revokeUserSessions,
  resetUserPassword,
  setUserStatus,
  updateUserPermissionOverrides,
  updateUserProfile,
  type CreateUserInput,
  type EffectivePermission,
  type ManagedUser,
} from '@/lib/api';
import { useAuth } from '@/lib/auth-store';
import { formatApiErrorMessage, t } from '@/lib/i18n';
import { IAM_ACCESS } from '@/lib/iam-access';
import { toast } from '@/lib/toast-store';

const ROLE_CODES = Object.values(SystemRole);

const EMPTY_FORM: CreateUserInput = {
  username: '',
  full_name: '',
  password: '',
  role_code: SystemRole.CASHIER,
  phone: '',
};

export default function UsersPage() {
  return (
    <RequirePermission permission={[...IAM_ACCESS.usersRead]}>
      <UsersPageContent />
    </RequirePermission>
  );
}

function UsersPageContent() {
  const qc = useQueryClient();
  const currentUser = useAuth((s) => s.user);
  const canManage = useAuth((s) => IAM_ACCESS.usersManage.some((p) => s.hasPermission(p)));
  const canOverride = useAuth((s) => IAM_ACCESS.overridesManage.some((p) => s.hasPermission(p)));
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<CreateUserInput>(EMPTY_FORM);
  const [formError, setFormError] = useState<string | null>(null);
  const [resetTarget, setResetTarget] = useState<ManagedUser | null>(null);
  const [newPassword, setNewPassword] = useState('');
  const [editTarget, setEditTarget] = useState<ManagedUser | null>(null);
  const [editFullName, setEditFullName] = useState('');
  const [editPhone, setEditPhone] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<ManagedUser | null>(null);
  const [accessTarget, setAccessTarget] = useState<ManagedUser | null>(null);
  const [accessChanges, setAccessChanges] = useState<Record<string, AccessEffect>>({});
  const [accessReason, setAccessReason] = useState('');
  const [accessSearch, setAccessSearch] = useState('');
  const [statusTarget, setStatusTarget] = useState<ManagedUser | null>(null);
  const [statusValue, setStatusValue] = useState<ManagedUser['account_status']>('active');
  const [statusReason, setStatusReason] = useState('');
  const [sessionTarget, setSessionTarget] = useState<ManagedUser | null>(null);
  const [sessionReason, setSessionReason] = useState('');

  const usersQuery = useQuery({ queryKey: ['users'], queryFn: listUsers });
  const rolesQuery = useQuery({ queryKey: ['roles'], queryFn: listRoles });
  const roleOptions =
    rolesQuery.data?.map((role) => ({
      code: role.code,
      label: role.is_system ? t(`role.${role.code}`) : role.name_ar,
    })) ?? ROLE_CODES.map((code) => ({ code, label: t(`role.${code}`) }));
  const invalidate = () => qc.invalidateQueries({ queryKey: ['users'] });

  const editMut = useMutation({
    mutationFn: () =>
      updateUserProfile(editTarget!.id, {
        full_name: editFullName.trim(),
        phone: editPhone.trim() || null,
        set_phone: true,
      }),
    onSuccess: () => {
      setEditTarget(null);
      invalidate();
      toast.success(t('users.updated_ok'));
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  const createMut = useMutation({
    mutationFn: () => createUser({ ...form, phone: form.phone || null }),
    onSuccess: () => {
      setShowForm(false);
      setForm(EMPTY_FORM);
      setFormError(null);
      invalidate();
      toast.success(t('users.created_ok'));
    },
    onError: (e) => {
      const msg = formatApiErrorMessage(e);
      setFormError(msg);
      toast.error(msg);
    },
  });

  const [roleConfirm, setRoleConfirm] = useState<{ id: string; role: string; name: string } | null>(
    null,
  );
  const roleMut = useMutation({
    mutationFn: (v: { id: string; role: string }) => changeUserRole(v.id, v.role),
    onSuccess: invalidate,
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });
  const statusMut = useMutation({
    mutationFn: () => setUserStatus(statusTarget!.id, statusValue, statusReason.trim()),
    onSuccess: () => {
      setStatusTarget(null);
      setStatusReason('');
      invalidate();
      toast.success(t('users.status_saved'));
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });
  const sessionsMut = useMutation({
    mutationFn: () => revokeUserSessions(sessionTarget!.id, sessionReason.trim()),
    onSuccess: () => {
      setSessionTarget(null);
      setSessionReason('');
      toast.success(t('users.sessions_revoked'));
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });
  const resetMut = useMutation({
    mutationFn: (v: { id: string; pw: string }) => resetUserPassword(v.id, v.pw),
    onSuccess: () => {
      setResetTarget(null);
      setNewPassword('');
      toast.success(t('users.reset_done'));
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });
  const deleteMut = useMutation({
    mutationFn: (id: string) => deleteUser(id),
    onSuccess: () => {
      setDeleteTarget(null);
      invalidate();
      toast.success(t('users.deleted_ok'));
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });
  const accessQuery = useQuery({
    queryKey: ['user-access', accessTarget?.id],
    queryFn: () => getUserAccess(accessTarget!.id),
    enabled: accessTarget !== null,
  });
  const accessMut = useMutation({
    mutationFn: () =>
      updateUserPermissionOverrides(accessTarget!.id, {
        expected_version: accessQuery.data!.version,
        reason: accessReason.trim(),
        changes: Object.entries(accessChanges).map(([code, effect]) => ({ code, effect })),
      }),
    onSuccess: () => {
      setAccessTarget(null);
      setAccessChanges({});
      setAccessReason('');
      setAccessSearch('');
      toast.success(t('users.access_saved'));
    },
    onError: (e) => toast.error(formatApiErrorMessage(e)),
  });

  const openAccessEditor = (user: ManagedUser) => {
    setAccessTarget(user);
    setAccessChanges({});
    setAccessReason('');
    setAccessSearch('');
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <PageHeader
        title={t('users.title')}
        actions={
          canManage && (
            <Button onClick={() => setShowForm((v) => !v)}>
              {showForm ? t('users.cancel') : t('users.add')}
            </Button>
          )
        }
      />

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
              <Field label={t('users.username')}>
                <Input
                  value={form.username}
                  onChange={(e) => setForm({ ...form, username: e.target.value })}
                  autoComplete="off"
                  required
                />
              </Field>
              <Field label={t('users.full_name')}>
                <Input
                  value={form.full_name}
                  onChange={(e) => setForm({ ...form, full_name: e.target.value })}
                  required
                />
              </Field>
              <Field label={t('users.password')}>
                <Input
                  type="password"
                  value={form.password}
                  onChange={(e) => setForm({ ...form, password: e.target.value })}
                  autoComplete="new-password"
                  required
                />
              </Field>
              <Field label={t('users.phone')}>
                <Input
                  value={form.phone ?? ''}
                  onChange={(e) => setForm({ ...form, phone: e.target.value })}
                  className="numeric"
                />
              </Field>
              <Field label={t('users.role')}>
                <Select
                  value={form.role_code}
                  onChange={(e) => setForm({ ...form, role_code: e.target.value })}
                >
                  {roleOptions.map((role) => (
                    <option key={role.code} value={role.code}>
                      {role.label}
                    </option>
                  ))}
                </Select>
              </Field>

              <div className="flex items-end gap-3">
                <Button type="submit" disabled={createMut.isPending}>
                  {createMut.isPending ? t('users.creating') : t('users.create')}
                </Button>
                {formError && <span className="text-sm text-danger">{formError}</span>}
              </div>
            </form>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardContent className="pt-6">
          {usersQuery.isLoading ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : (
            <table className="w-full text-start text-sm">
              <thead>
                <tr className="border-b border-border text-start text-xs text-muted-text">
                  <th className="p-2 text-start">{t('users.username')}</th>
                  <th className="p-2 text-start">{t('users.full_name')}</th>
                  <th className="p-2 text-start">{t('users.role')}</th>
                  <th className="p-2 text-start">{t('users.status')}</th>
                  <th className="p-2 text-start">{t('users.actions')}</th>
                </tr>
              </thead>
              <tbody>
                {(usersQuery.data ?? []).map((u) => {
                  const isSelf = u.id === currentUser?.id || u.username === currentUser?.username;
                  return (
                    <tr key={u.id} className="border-b border-border/60">
                      <td className="p-2 font-medium text-text">
                        <div className="flex items-center gap-2">
                          <span>{u.username}</span>
                          {isSelf && (
                            <Badge tone="primary" className="text-[10px]">
                              {t('users.current_user')}
                            </Badge>
                          )}
                        </div>
                      </td>
                      <td className="p-2 text-text-secondary">{u.full_name}</td>
                      <td className="p-2">
                        <Select
                          className="h-8"
                          value={u.role ?? ''}
                          disabled={isSelf || !canManage}
                          title={isSelf ? t('users.cannot_modify_self') : undefined}
                          onChange={(e) =>
                            setRoleConfirm({ id: u.id, role: e.target.value, name: u.full_name })
                          }
                        >
                          {/* A viewer may not list roles: keep the user's own code shown. */}
                          {u.role && !roleOptions.some((role) => role.code === u.role) && (
                            <option value={u.role}>{u.role}</option>
                          )}
                          {roleOptions.map((role) => (
                            <option key={role.code} value={role.code}>
                              {role.label}
                            </option>
                          ))}
                        </Select>
                      </td>
                      <td className="p-2">
                        <Badge tone={u.account_status === 'active' ? 'success' : 'neutral'}>
                          {t(`users.${u.account_status}`)}
                        </Badge>
                      </td>
                      <td className="flex flex-wrap gap-2 p-2">
                        {canManage && (
                          <>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => {
                                setEditTarget(u);
                                setEditFullName(u.full_name);
                                setEditPhone(u.phone ?? '');
                              }}
                            >
                              {t('users.edit')}
                            </Button>
                            <Button
                              size="sm"
                              variant={u.account_status === 'active' ? 'outline' : 'primary'}
                              disabled={isSelf}
                              title={isSelf ? t('users.cannot_modify_self') : undefined}
                              onClick={() => {
                                setStatusTarget(u);
                                setStatusValue(
                                  u.account_status === 'active' ? 'suspended' : 'active',
                                );
                                setStatusReason('');
                              }}
                            >
                              {u.account_status === 'active'
                                ? t('users.suspend')
                                : t('users.activate')}
                            </Button>
                            {!isSelf && (
                              <Button size="sm" variant="ghost" onClick={() => setSessionTarget(u)}>
                                {t('users.revoke_sessions')}
                              </Button>
                            )}
                            <Button size="sm" variant="ghost" onClick={() => setResetTarget(u)}>
                              {t('users.reset_password')}
                            </Button>
                          </>
                        )}
                        {!isSelf && canOverride && (
                          <Button size="sm" variant="outline" onClick={() => openAccessEditor(u)}>
                            {t('users.manage_access')}
                          </Button>
                        )}
                        {!isSelf && canManage && (
                          <Button
                            size="sm"
                            variant="ghost"
                            className="text-danger hover:bg-danger-soft hover:text-danger"
                            onClick={() => setDeleteTarget(u)}
                          >
                            {t('users.delete')}
                          </Button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>

      {/* Password reset — a proper modal (never a browser prompt; CLAUDE.md UX rule) */}
      <Modal
        open={resetTarget !== null}
        onClose={() => setResetTarget(null)}
        title={`${t('users.reset_password')} — ${resetTarget?.username ?? ''}`}
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (resetTarget && newPassword) {
              resetMut.mutate({ id: resetTarget.id, pw: newPassword });
            }
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="new-pw">{t('users.reset_prompt')}</Label>
            <Input
              id="new-pw"
              type="password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              autoComplete="new-password"
              autoFocus
              required
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setResetTarget(null)}>
              {t('users.cancel')}
            </Button>
            <Button type="submit" variant="danger" disabled={resetMut.isPending}>
              {t('users.reset_password')}
            </Button>
          </div>
        </form>
      </Modal>

      <Modal
        open={statusTarget !== null}
        onClose={() => setStatusTarget(null)}
        title={t('users.change_status')}
      >
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            statusMut.mutate();
          }}
        >
          <Field label={t('users.status')}>
            <Select
              value={statusValue}
              onChange={(event) =>
                setStatusValue(event.target.value as ManagedUser['account_status'])
              }
            >
              <option value="active">{t('users.active')}</option>
              <option value="suspended">{t('users.suspended')}</option>
              <option value="pending">{t('users.pending')}</option>
              <option value="deactivated">{t('users.deactivated')}</option>
            </Select>
          </Field>
          <Field label={t('users.status_reason')}>
            <Input
              value={statusReason}
              onChange={(event) => setStatusReason(event.target.value)}
              required
            />
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setStatusTarget(null)}>
              {t('users.cancel')}
            </Button>
            <Button type="submit" disabled={statusMut.isPending || !statusReason.trim()}>
              {statusMut.isPending ? t('users.saving') : t('common.save')}
            </Button>
          </div>
        </form>
      </Modal>

      <Modal
        open={sessionTarget !== null}
        onClose={() => setSessionTarget(null)}
        title={t('users.revoke_sessions')}
      >
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            sessionsMut.mutate();
          }}
        >
          <p className="text-sm text-text-secondary">{t('users.revoke_sessions_hint')}</p>
          <Field label={t('users.status_reason')}>
            <Input
              value={sessionReason}
              onChange={(event) => setSessionReason(event.target.value)}
              required
            />
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setSessionTarget(null)}>
              {t('users.cancel')}
            </Button>
            <Button
              type="submit"
              variant="danger"
              disabled={sessionsMut.isPending || !sessionReason.trim()}
            >
              {sessionsMut.isPending ? t('users.saving') : t('users.revoke_sessions')}
            </Button>
          </div>
        </form>
      </Modal>

      <Modal
        open={accessTarget !== null}
        onClose={() => setAccessTarget(null)}
        title={`${t('users.manage_access')} — ${accessTarget?.username ?? ''}`}
      >
        {accessQuery.isLoading ? (
          <div className="flex justify-center py-8">
            <Spinner />
          </div>
        ) : accessQuery.data ? (
          <div className="space-y-4">
            <div className="rounded-[var(--radius-md)] bg-surface p-3 text-sm">
              <p className="font-semibold text-text">{t('users.access_title')}</p>
              <p className="text-text-secondary">{t('users.access_hint')}</p>
              <p className="mt-1 text-xs text-muted-text">
                {t('users.access_version')}: {accessQuery.data.version}
              </p>
            </div>
            <Input
              value={accessSearch}
              onChange={(e) => setAccessSearch(e.target.value)}
              placeholder={t('users.access_search')}
              aria-label={t('users.access_search')}
            />
            <div className="max-h-[45vh] space-y-2 overflow-y-auto pe-1">
              {accessQuery.data.permissions
                .filter((item) => item.code.toLowerCase().includes(accessSearch.toLowerCase()))
                .map((item) => (
                  <PermissionRow
                    key={item.code}
                    item={item}
                    effect={accessChanges[item.code] ?? item.effect ?? 'inherit'}
                    onChange={(effect) =>
                      setAccessChanges((current) => ({ ...current, [item.code]: effect }))
                    }
                  />
                ))}
            </div>
            <Field label={t('users.access_reason')}>
              <Input
                value={accessReason}
                onChange={(e) => setAccessReason(e.target.value)}
                placeholder={t('users.access_reason_placeholder')}
                required
              />
            </Field>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={() => setAccessTarget(null)}>
                {t('users.cancel')}
              </Button>
              <Button
                type="button"
                disabled={
                  accessMut.isPending ||
                  !accessReason.trim() ||
                  Object.keys(accessChanges).length === 0
                }
                onClick={() => accessMut.mutate()}
              >
                {accessMut.isPending ? t('users.saving_access') : t('common.save')}
              </Button>
            </div>
          </div>
        ) : (
          <p className="text-sm text-danger">{t('users.access_load_failed')}</p>
        )}
      </Modal>

      {/* Edit user profile modal */}
      <Modal
        open={editTarget !== null}
        onClose={() => setEditTarget(null)}
        title={`${t('users.edit_profile')} — ${editTarget?.username ?? ''}`}
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (editTarget) {
              editMut.mutate();
            }
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="edit-name">{t('users.full_name')}</Label>
            <Input
              id="edit-name"
              value={editFullName}
              onChange={(e) => setEditFullName(e.target.value)}
              required
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="edit-phone">{t('users.phone')}</Label>
            <Input
              id="edit-phone"
              value={editPhone}
              onChange={(e) => setEditPhone(e.target.value)}
              className="numeric"
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setEditTarget(null)}>
              {t('users.cancel')}
            </Button>
            <Button type="submit" disabled={editMut.isPending}>
              {t('common.save')}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Delete user confirmation modal */}
      <Modal
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        title={t('users.delete')}
      >
        <div className="space-y-4">
          <p className="text-sm text-text-secondary">{t('users.delete_confirm')}</p>
          <div className="rounded-[var(--radius-md)] bg-surface p-3 text-sm">
            <p className="font-semibold text-text">{deleteTarget?.full_name}</p>
            <p className="font-mono text-xs text-muted-text">@{deleteTarget?.username}</p>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="outline"
              disabled={deleteMut.isPending}
              onClick={() => setDeleteTarget(null)}
            >
              {t('users.cancel')}
            </Button>
            <Button
              type="button"
              variant="danger"
              disabled={deleteMut.isPending}
              onClick={() => {
                if (deleteTarget) deleteMut.mutate(deleteTarget.id);
              }}
            >
              {deleteMut.isPending ? t('users.creating') : t('users.delete')}
            </Button>
          </div>
        </div>
      </Modal>

      <ConfirmDialog
        open={roleConfirm !== null}
        onClose={() => setRoleConfirm(null)}
        onConfirm={() => {
          if (roleConfirm) roleMut.mutate({ id: roleConfirm.id, role: roleConfirm.role });
          setRoleConfirm(null);
        }}
        pending={roleMut.isPending}
        title={t('confirm.change_role.title')}
        message={t('confirm.change_role.body')
          .replace('{name}', roleConfirm?.name ?? '')
          .replace(
            '{role}',
            roleConfirm
              ? (roleOptions.find((r) => r.code === roleConfirm.role)?.label ?? roleConfirm.role)
              : '',
          )}
        confirmLabel={t('common.save')}
        cancelLabel={t('users.cancel')}
        danger={false}
      />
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

type AccessEffect = 'allow' | 'deny' | 'inherit';

function PermissionRow({
  item,
  effect,
  onChange,
}: {
  item: EffectivePermission;
  effect: AccessEffect;
  onChange: (effect: AccessEffect) => void;
}) {
  const checked = effect === 'allow' || (effect === 'inherit' && item.role_granted);
  const source = effect === 'inherit' ? (item.role_granted ? 'role' : 'none') : effect;
  const nextEffect: AccessEffect = checked ? 'deny' : 'allow';
  return (
    <div className="flex items-center gap-3 rounded-[var(--radius-md)] border border-border/70 p-3">
      <input
        type="checkbox"
        checked={checked}
        onChange={() => onChange(nextEffect)}
        className="h-4 w-4 accent-primary"
        aria-label={item.code}
      />
      <div className="min-w-0 flex-1">
        <p className="truncate font-mono text-sm text-text">{item.code}</p>
        <p className="text-xs text-muted-text">{t(`users.access_source_${source}`)}</p>
      </div>
      {effect !== 'inherit' && (
        <Button size="sm" variant="ghost" onClick={() => onChange('inherit')}>
          {t('users.access_inherit')}
        </Button>
      )}
    </div>
  );
}
