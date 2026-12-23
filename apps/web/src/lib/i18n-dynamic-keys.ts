/**
 * Server-supplied and shared-constant i18n keys (backlog B22).
 *
 * A `t(<expr>)` call whose argument carries no literal cannot be checked from
 * the call site, so it used to be verified by hand at every milestone. Each
 * such call site is declared here with the namespace it draws from.
 *
 * `apps/web/scripts/check-i18n.mjs` enforces both directions:
 *   - an undeclared opaque `t(...)` call fails the gate;
 *   - a declared namespace must still have keys in BOTH dictionaries, and a
 *     declaration whose call site disappeared fails as stale.
 *
 * Adding an entry is a statement about where the key comes from — it is not an
 * escape hatch from checking: the namespace itself is still verified.
 */
export type DynamicKeySource = {
  /** Path relative to apps/web/src. */
  file: string;
  /** The exact argument expression, whitespace-collapsed. */
  expr: string;
  /** Dictionary namespace the value is built in. */
  namespace: string;
};

export const DYNAMIC_KEY_SOURCES: DynamicKeySource[] = [
  {
    file: 'app/(app)/devices/page.tsx',
    expr: 'stateKey(device.state)',
    namespace: 'devices.state.',
  },
  {
    file: 'app/(app)/notifications/page.tsx',
    expr: 'row.body_key',
    namespace: 'alerts.msg.',
  },
  {
    file: 'components/topbar.tsx',
    expr: 'row.body_key',
    namespace: 'alerts.msg.',
  },
  {
    file: 'components/topbar.tsx',
    expr: 'row.title_key',
    namespace: 'alerts.rule_',
  },
  {
    file: 'components/topbar.tsx',
    expr: 'item.labelKey',
    namespace: 'nav.',
  },
  {
    file: 'app/(app)/page.tsx',
    expr: 'item.labelKey',
    namespace: 'nav.',
  },
  {
    file: 'components/sidebar.tsx',
    expr: 'item.labelKey',
    namespace: 'nav.',
  },
  {
    file: 'app/(app)/settings/page.tsx',
    expr: 'ACCENTS[item].label',
    namespace: 'app_settings.color_',
  },
  {
    file: 'components/command-palette.tsx',
    expr: 'item.labelKey',
    namespace: 'nav.',
  },
  {
    file: 'components/tab-bar.tsx',
    expr: 'labelKey',
    namespace: 'nav.',
  },
  {
    file: 'app/(app)/shortages/page.tsx',
    expr: 's.reason_key',
    namespace: 'shortages.substitute_reason_',
  },
  {
    file: 'app/login/page.tsx',
    expr: 'errors.username.message',
    namespace: 'login.',
  },
  {
    file: 'app/login/page.tsx',
    expr: 'errors.password.message',
    namespace: 'login.',
  },
  {
    file: 'components/medication-editor.tsx',
    expr: 'lvlErr',
    namespace: 'catalog.err_',
  },
  // The first-run wizard turns an API error code into the sentence the
  // pharmacist reads, exactly like formatApiErrorMessage does, so the code
  // arrives as a variable and the namespace is the whole error registry.
  { file: 'app/(app)/setup/page.tsx', expr: 'key', namespace: 'errors.' },
  {
    file: 'app/(app)/page.tsx',
    expr: 'section.titleKey',
    namespace: 'dashboard.section.',
  },
  {
    file: 'components/topbar.tsx',
    expr: 'group.labelKey',
    namespace: 'topbar.group.',
  },
];
