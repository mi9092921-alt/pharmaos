/** IAM read/manage matrix. UX only; mirrors the capabilities in
 * apps/api/src/pharmaos_api/services/authorization_service.py, which decide. */
export const IAM_ACCESS = {
  usersRead: ['settings.users', 'users.view', 'users.manage'],
  usersManage: ['settings.users', 'users.manage'],
  overridesManage: ['settings.users', 'permissions.manage'],
  rolesRead: ['settings.users', 'roles.view', 'roles.manage'],
  rolesManage: ['settings.users', 'roles.manage'],
} as const;
