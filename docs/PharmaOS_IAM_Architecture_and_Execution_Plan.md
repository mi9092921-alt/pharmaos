# PharmaOS IAM — Architecture and Execution Plan

## Scope

This document turns the attached Arabic engineering plan into an executable
baseline for PharmaOS. The implementation is incremental: existing single-role
RBAC and branch isolation remain compatible while authorization moves behind one
service.

## Phase 0 audit — 20 December 2026

| Area                 | Finding                                                                 | Decision                                                                     |
| -------------------- | ----------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| Role authorization   | `deps.py` queried `role_permissions` directly in three guard paths.     | All permission decisions go through `AuthorizationService`.                  |
| Mobile authorization | `services/mobile_auth.py` had a separate SQL check for `mobile.access`. | Reuse the same service as web routes.                                        |
| Permission catalog   | `permissions` stored only `code`.                                       | Add catalog metadata columns without changing existing codes.                |
| User overrides       | No individual ALLOW/DENY/INHERIT model existed.                         | Add append-only `user_permission_overrides` with expiry and revocation.      |
| Concurrency          | No access-specific optimistic version existed.                          | Add `users.access_version`; override batches require `expected_version`.     |
| Branch scope         | Already centralized in `branch_access.py`.                              | Keep scope independent from permission decisions.                            |
| Frontend             | `auth-store.ts` derived permissions from the static role matrix.        | Consume server-computed effective permissions; UI has no security authority. |
| Audit                | Existing append-only `audit_logs` and registry are usable.              | Add access-change and authorization-denial event codes.                      |

## Authorization contract

`AuthorizationService` is the only application layer allowed to decide whether a
permission is granted:

```text
(role permissions ∪ active user ALLOW overrides) − active user DENY overrides
```

Expired or revoked overrides are ignored for authorization but retained for
audit/history. Branch membership remains a separate decision in
`branch_access.py`; an ALLOW override never creates branch access.

## API introduced in the first implementation slice

- `GET /api/v1/permissions` — catalog used by administration screens.
- `GET /api/v1/users/{id}/access` — effective permissions and their source.
- `PUT /api/v1/users/{id}/permission-overrides` — atomic ALLOW/DENY/INHERIT batch.
- `GET /api/v1/audit/access-events` — access-management audit events.
- `GET/POST /api/v1/roles` — list and create roles.
- `POST /api/v1/roles/clone`, `GET /api/v1/roles/compare` — role engineering.
- `PUT/POST/DELETE /api/v1/roles/{id}/permissions*` and `/api/v1/roles/{id}` —
  preview, apply, and safely retire custom roles.
- `POST /api/v1/users/{id}/status` and `/sessions/revoke` — lifecycle and
  immediate session revocation.
- `auth/login`, `auth/refresh`, and `auth/me` now include effective permission codes.

## Implementation progress — 20 December 2026

The repository now also contains the next operational slice:

- Custom role list/create/clone/delete, permission editing, preview, and comparison.
- Separate IAM capability codes (`users.*`, `roles.*`, `permissions.*`, `audit.view`,
  and `security.manage`) with compatibility for the existing owner guard.
- Account lifecycle states (`pending`, `active`, `suspended`, `deactivated`),
  status reasons, last-login tracking, forced password-change flag, and an
  administrator endpoint to revoke all sessions.
- Role-impact previews and protection against deleting a role still assigned to users.
- Frontend role comparison and pre-save impact preview.

All mutation requests require the existing owner-level `settings.users` guard,
CSRF, a non-empty reason, and an `expected_version`. The target account cannot
be the actor's own account in this slice. The server validates every code against
the catalog, locks the target user, and commits the whole batch atomically.

## Acceptance gates

1. `require_permission`, `require_any_permission`, `require_all_permissions`,
   programmatic checks, and mobile access use the same service.
2. ALLOW, DENY, INHERIT, expiry, unknown-code, stale-version, and audit cases
   have backend coverage.
3. `auth/me` is the frontend source of effective permissions.
4. Existing RBAC seed and branch-isolation behavior remain green.

## Remaining slices

Sessions/devices inventory, MFA/step-up, separation-of-duties, dual approval,
periodic access reviews, break-glass controls, and multi-role assignments remain
later phases because this repository has no existing session registry, MFA
provider, or policy engine to extend safely without a separate design and
migration. The implemented session operation is an immediate token-version
revocation, which is fail-closed and does not pretend to provide device inventory.
