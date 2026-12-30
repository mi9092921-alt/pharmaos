# PharmaOS design modernization — implementation report

## 1. Developed

- Added semantic design tokens for primary, surface, elevated surface, background, border, text, muted text, success, warning, danger, info, focus, and disabled states.
- Added persisted light/dark theme preference using local storage; no sensitive data is stored.
- Added shared typed UI primitives in `packages/ui`: `Field`, `SearchField`, `PageHeader`, `Stat`, `EmptyState`, `Ltr`, and `OverflowFades`.
- Added a typed, semantic `DataTable` with horizontal overflow, accessible column headers, empty-state rendering, and row-key support.
- Replaced duplicated sidebar grouping metadata with a single permission-aware navigation registry.
- Added responsive navigation: desktop sidebar plus a small-screen drawer with focusable controls and real routes only.
- Added Ctrl/Cmd+K quick search with permission-filtered navigation and debounced catalog/customer sources backed by existing API functions.
- Added guarded internal `/design` preview for tokens, themes, reusable components, state badges, and RTL/LTR numeric isolation.
- Added a route-backed workspace tab strip with session persistence, a ten-tab cap, multiple independent POS URLs, close navigation, and a confirmation path for tabs marked dirty.
- Made the root formatter gate Windows-safe by excluding generated/local directories from broad Prettier scans.
- Migrated the primary operational screens to the shared `PageHeader`: POS, Catalog, Inventory, Reports, Returns, Cashier, Compliance, and Users. Existing branch selectors, permission checks, actions, and API calls were preserved.
- Migrated the Catalog table and the main Inventory stock table to `DataTable`; inventory cost cells are rendered only when the existing financial-visibility rule allows them.

## 2. New screens

- `/design` — internal design-system preview; hidden from operational navigation and guarded by `settings.view`.

No new operational screen was declared complete without a proven API contract.

## 3. Redesigned screens

- Authenticated application shell, sidebar navigation, and topbar utility area.
- Workspace tab strip is part of the shell; it tracks route identity only until a screen opts into dirty-state/state preservation.
- Consistent page-header/action layout across the main operational screen family.
- Existing pages consume the shared token layer through global semantic aliases while they migrate away from raw slate/white values.
- Catalog and Inventory table density, overflow, header semantics, and empty states now share the same table primitive without changing their API query contracts.

## 4. Shared components

See `packages/ui/src/index.ts` and the added component files under `packages/ui/src/`.

## 5. Architectural decisions

- Navigation is a single registry containing route, translation key, icon, section, permission, readiness, and internal-only status.
- Permission filtering is applied at navigation and route-preview UX boundaries only; backend authorization remains the source of truth.
- Command search uses existing API functions and `Promise.allSettled` so partial source failures preserve usable results.
- Theme preference is a local UI preference and does not affect offline/API contracts.
- Workspace tabs are session UI state only; they do not claim independent per-tab screen state.
- Domain workflows remain incremental because financial, inventory, branch-isolation, and audit features need contract-level verification before visual changes.
- The Inventory migration intentionally stops at the main stock table; batch, expiry, receiving, and report tables retain their workflow-specific controls until each can be reviewed independently.

## 6. API/database changes

None. Existing `searchMedications` and `listCustomers` endpoints are reused; no endpoint or migration was added.

## 7. Files changed

- `apps/web/src/app/globals.css`
- `apps/web/src/app/providers.tsx`
- `apps/web/src/app/(app)/design/page.tsx`
- `apps/web/src/components/sidebar.tsx`
- `apps/web/src/components/topbar.tsx`
- `apps/web/src/components/command-palette.tsx`
- `apps/web/src/components/command-palette-mount.tsx`
- `apps/web/src/components/theme-toggle.tsx`
- `apps/web/src/components/tab-bar.tsx`
- `apps/web/src/lib/nav.ts`
- `apps/web/src/lib/theme-store.ts`
- `apps/web/src/lib/tabs-store.ts`
- `apps/web/src/lib/tabs-store.test.ts`
- `apps/web/src/lib/pos-workspace.ts`
- `apps/web/src/lib/pos-workspace.test.ts`
- `apps/web/src/app/(app)/pos/page.tsx`
- `apps/web/src/app/(app)/catalog/page.tsx`
- `apps/web/src/app/(app)/inventory/page.tsx`
- `apps/web/src/app/(app)/reports/page.tsx`
- `apps/web/src/app/(app)/returns/page.tsx`
- `apps/web/src/app/(app)/cashier/page.tsx`
- `apps/web/src/app/(app)/compliance/page.tsx`
- `apps/web/src/app/(app)/users/page.tsx`
- `packages/ui/src/data-table.tsx`
- `packages/ui/src/data-table.test.tsx`
- `packages/ui/src/index.ts`
- `apps/web/src/lib/i18n.ts`
- `packages/ui/src/{field,search-field,page-header,stat,empty-state,ltr,overflow-fade,index,icon}.tsx`
- `docs/design/feature-adoption-matrix.md`
- `docs/design/implementation-report.md`
- `.prettierignore`
- `package.json`

## 8. Verification

- `pnpm --filter @pharmaos/ui typecheck` — PASS.
- `pnpm format:check` — PASS.
- `pnpm lint` — PASS.
- `pnpm typecheck` — PASS.
- `pnpm check:i18n` — PASS.
- `pnpm test` — PASS before this follow-up (`11` UI tests + `52` web tests); the current follow-up suites are `13/13` UI and `55/55` web.
- `pnpm --filter @pharmaos/ui test` — PASS (`13/13`).
- `pnpm --filter @pharmaos/web typecheck` — PASS.
- `pnpm --filter @pharmaos/web test` — PASS before the POS workspace addition; focused tabs/POS workspace suite `6/6`.
- `pnpm --filter @pharmaos/web lint` — PASS.
- `pnpm --filter @pharmaos/web check:i18n` — PASS.
- `pnpm --filter @pharmaos/web build` — PASS; Next generated all 29 routes, including `/design`.

## 9. Not run / blocked

- Root build was not rerun after the latest table-only changes; the web production build passed after the multiple-POS implementation and generated all 29 web routes.
- Browser screenshots at 1440×900, 1024×768, 768×1024, and 390×844 were not captured in this environment.
- Backend, database, Windows, Electron, LAN, and printer gates were not changed or rerun.

## 10. Known issues

- Existing pages still contain legacy raw utility colors and workflow-specific tables; semantic aliases keep them coherent, but a page-by-page migration is still needed for complete dark-mode fidelity.
- The palette searches catalog medications and customers; POS search needs a verified active-branch selection contract before adding a branch-scoped query.
- The responsive drawer and tab strip are implemented, but visual capture and screen-reader regression checks remain pending.

## 11. Deferred features

Roles, audit, personal security settings, branch administration, supplier returns, opening balances, reconciliation, multi-tab dirty-state semantics, and broad domain visual redesigns remain deferred until their API/database contracts and regression fixtures are audited. POS, Catalog, and Inventory modernization is deliberately incremental; no unsupported operational action was added. See the adoption matrix for the rationale.
