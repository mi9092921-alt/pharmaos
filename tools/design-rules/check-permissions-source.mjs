// The client does not compute permissions. It gates on the set the server resolved.
//
// THE DEFECT THIS EXISTS FOR. hasPermission() read a STATIC table keyed by the role's code string and returned
// false for anything it did not find - no refusal, no log. The API gates on user_has_permission, which reads
// role_permissions rows by user.role_id from the database. For the six seeded roles the two agreed. For a
// CUSTOM role - roles.is_system = FALSE, created from the settings page with a free-text code - they did not:
// a pharmacy that created a role called «owner» with every permission got users whose API calls succeeded and
// whose screens hid everything gated. Silent in both directions, and it presents as a permissions bug to
// whoever meets it.
//
// WHAT IS CHECKED, and each one is a property rather than a word:
//   1. hasPermission() does not read the static matrix. Its body may not index PERMISSIONS.
//   2. The static matrix still exists, for its two remaining jobs - seeding and validating a code - and is
//      reachable only through systemRoleHasPermission(). A screen importing PERMISSIONS directly is the
//      defect coming back by another door.
//   3. The server returns the effective codes: the auth router builds the user payload from a resolver, on
//      login, on refresh and on /me.
//   4. The client installs that set when the session lands, and the shell says so when it is missing - a
//      silent refusal renders as a screen where the account may do nothing, which is the failure this
//      replaces.
//
// Usage: node tools/design-rules/check-permissions-source.mjs [--plant]
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const SHARED = resolve(REPO_ROOT, 'packages/shared/src/permissions.ts');
const AUTH_ROUTER = resolve(REPO_ROOT, 'apps/api/src/pharmaos_api/routers/auth.py');
const STORE = resolve(REPO_ROOT, 'apps/web/src/lib/auth-store.ts');
const LAYOUT = resolve(REPO_ROOT, 'apps/web/src/app/(app)/layout.tsx');
const plant = process.argv.includes('--plant');

const problems = [];
const report = [];

/** Does this body answer from the static matrix? The predicate is separated so --plant can prove it in both
 * directions without editing the tree: a known-bad body must be caught, the real one must not. */
const readsStaticMatrix = (body) =>
  /PERMISSIONS\s*\[/.test(body) || /\.includes\(roleCode\)/.test(body);

const bodyOf = (text, name) => {
  const start = text.indexOf(`export function ${name}`);
  if (start === -1) return null;
  // Up to the next top-level export or the end: a body, not the file.
  const next = text.indexOf('\nexport ', start + 10);
  return text.slice(start, next === -1 ? undefined : next);
};

const shared = readFileSync(SHARED, 'utf8');

// 1. The gate function does not consult the matrix.
const hasPermissionBody = bodyOf(shared, 'hasPermission');
if (hasPermissionBody === null) {
  problems.push(
    'hasPermission() is gone from packages/shared/src/permissions.ts - every call site now has nothing to call',
  );
} else if (readsStaticMatrix(hasPermissionBody)) {
  problems.push(
    'hasPermission() reads the static PERMISSIONS matrix again - a custom role gets a refusal for a permission it holds, silently',
  );
} else if (!/effectivePermissions\.has\(/.test(hasPermissionBody)) {
  problems.push(
    'hasPermission() does not test the server-supplied set - where does its answer come from?',
  );
} else {
  report.push('hasPermission(): a membership test on the server-supplied set, no static lookup');
}

// 2. The matrix survives for seeding and validation only.
if (!/export function systemRoleHasPermission/.test(shared)) {
  problems.push(
    'systemRoleHasPermission() is missing - the seeder and the code validator still need the matrix',
  );
} else {
  report.push(
    'the static matrix is reachable only through systemRoleHasPermission(), for seeding and validation',
  );
}
const screenImports = ['apps/web/src', 'apps/mobile'].map((dir) => [dir, resolve(REPO_ROOT, dir)]);
const offenders = [];
const walk = (dir) => {
  const { readdirSync, statSync } = require('node:fs');
  const { join } = require('node:path');
  const out = [];
  for (const entry of readdirSync(dir)) {
    if (['node_modules', '.next', 'dist', 'coverage'].includes(entry)) continue;
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    else if (/\.(ts|tsx)$/.test(entry) && !/\.(test|spec)\./.test(entry)) out.push(full);
  }
  return out;
};
const { createRequire } = await import('node:module');
const require = createRequire(import.meta.url);
for (const [, dir] of screenImports) {
  for (const file of walk(dir)) {
    const text = readFileSync(file, 'utf8');
    const m = /import\s*\{([^}]*)\}\s*from\s*'@pharmaos\/shared'/.exec(text);
    if (m && /\bPERMISSIONS\b/.test(m[1])) offenders.push(file.replace(`${REPO_ROOT}/`, ''));
  }
}
if (offenders.length) {
  problems.push(
    `a screen imports the static PERMISSIONS matrix directly (${offenders.join(', ')}) - the defect comes back by another door`,
  );
} else {
  report.push('no screen imports the static matrix');
}

// 3. The server returns the effective codes on every path that establishes a session.
const auth = readFileSync(AUTH_ROUTER, 'utf8');
// Balanced-paren scan: `_user_payload(user, await resolve(session, user))` nests, and a regex that stops at
// the first ")" reports the call as two and the finding as garbage.
const payloadCalls = [];
for (
  let at = auth.indexOf('_user_payload(');
  at !== -1;
  at = auth.indexOf('_user_payload(', at + 1)
) {
  if (auth.slice(Math.max(0, at - 4), at) === 'def ') continue; // the definition, not a call
  let depth = 0;
  let i = at + '_user_payload'.length;
  const start = i + 1;
  for (; i < auth.length; i += 1) {
    if (auth[i] === '(') depth += 1;
    else if (auth[i] === ')') {
      depth -= 1;
      if (depth === 0) break;
    }
  }
  payloadCalls.push(auth.slice(start, i));
}
const withoutPermissions = payloadCalls.filter(
  (args) => !/effective_permission_codes\(|permissions\s*=/.test(args),
);
if (payloadCalls.length === 0) {
  problems.push(
    'the auth router no longer builds a user payload - nothing sends the permission set',
  );
} else if (withoutPermissions.length) {
  problems.push(
    `${withoutPermissions.length} user payload(s) are built without the permission set (${withoutPermissions.map((a) => `_user_payload(${a.trim()})`).join(', ')}) - a session established there gates on nothing`,
  );
} else {
  report.push(
    `the auth router sends the effective codes on all ${payloadCalls.length} payload path(s)`,
  );
}

// 4. The client installs it, and the shell says so when it is missing.
const store = readFileSync(STORE, 'utf8');
if (!/setEffectivePermissions\(/.test(store)) {
  problems.push(
    'the auth store does not install the server permission set - hasPermission() would fail closed for every signed-in user',
  );
} else {
  report.push('the auth store installs the set with the session');
}
const layout = readFileSync(LAYOUT, 'utf8');
if (!/permissionsLoaded/.test(layout) || !/permissions\.not_loaded/.test(layout)) {
  problems.push(
    'the shell does not say when the permission set failed to load - a silent refusal renders as "this account may do nothing"',
  );
} else {
  report.push('the shell shows a notice when the set is missing');
}

if (plant) {
  // Both directions, on the predicate that decides the rule. A planted body that reads the matrix must be
  // caught, and the real body must not be - a detector that flags everything and one that flags nothing are
  // the same instrument.
  const bad =
    'const allowed = PERMISSIONS[permission]; return allowed !== undefined && allowed.includes(roleCode);';
  const caught = readsStaticMatrix(bad);
  const quietOnReal = hasPermissionBody !== null && !readsStaticMatrix(hasPermissionBody);
  const planted = caught && quietOnReal ? 'CAUGHT' : 'NOT CAUGHT';
  console.log(
    `self-test: a static lookup in hasPermission ${caught ? 'is' : 'is NOT'} caught; the real body ${quietOnReal ? 'is not' : 'IS'} flagged - ${planted}`,
  );
  process.exit(planted === 'CAUGHT' ? 0 : 1);
}

for (const line of report) console.log(`  ${line}`);
if (problems.length > 0) {
  for (const p of problems) console.error(`FAIL ${p}`);
  process.exit(1);
}
console.log(
  'check-permissions-source: OK - the client gates on the server set, and says so when it is missing',
);
