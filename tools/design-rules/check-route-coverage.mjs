// ROUTE COVERAGE: every page in the product is either measured by a harness page or named as not measured.
//
// THE DEFECT THIS EXISTS FOR. The target-size run measured 120 of 124 rows and printed its own NOT COVERED block
// naming nine routes - and those nine were counted as nothing rather than as missing. A control under the floor
// is a screen that is hard to press; a route with no harness page is a screen nobody has ever looked at. The
// second is worse and it was invisible, because the population of "the product" was whatever the harness happened
// to render.
//
// THE MAP IS THE ONE THAT ALREADY EXISTS. `apps/web/harness/target-size-pages.json` maps every route in src/app
// either to the harness page that renders it or to `{unreachable: <reason>}`. check:target-size already refuses
// to run when a route is missing from it; that check needs a built bundle and a Chrome, so the question "how much
// of the product has never been measured" could only be asked by paying for a sweep. This asks it in a second.
//
// WHAT IT CANNOT SEE: whether the harness page it names actually renders that route, or whether an unreachable
// declaration is the right call rather than a lane giving up. It counts and it lists; the reasons are read by a
// person, and that is why every one of them is printed.
//
// Usage: node tools/design-rules/check-route-coverage.mjs [--self-test]

import { readdirSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const APP = resolve(ROOT, 'apps/web/src/app');
const MAP = resolve(ROOT, 'apps/web/harness/target-size-pages.json');

/** Every route in the app, by the same rule check:target-size uses - a directory with a page.tsx. */
export function routesIn(dir, prefix = '', out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.isDirectory()) routesIn(resolve(dir, entry.name), `${prefix}${entry.name}/`, out);
    else if (entry.name === 'page.tsx') {
      const route = `/${prefix.replace(/\(app\)\/?/g, '').replace(/\/$/, '')}`;
      out.push(route === '/' ? '/' : route);
    }
  }
  return out;
}

/** The verdict, as a pure function so the self-test can prove it both ways without a second tree. */
export function judge(routes, mapping) {
  const measured = [];
  const unreachable = [];
  const missing = [];
  for (const route of routes) {
    const entry = mapping[route];
    if (entry === undefined) missing.push(route);
    else if (typeof entry === 'string') measured.push(route);
    else if (entry && typeof entry.unreachable === 'string')
      unreachable.push({ route, reason: entry.unreachable });
    else missing.push(route);
  }
  return { measured, unreachable, missing };
}

const selfTest = process.argv.includes('--self-test');
if (selfTest) {
  const arms = [];
  const clean = judge(['/', '/pos'], { '/': 'home', '/pos': 'pos' });
  arms.push([
    'two mapped routes are measured and nothing is missing',
    clean.measured.length === 2 && clean.missing.length === 0,
  ]);
  const declared = judge(['/login'], { '/login': { unreachable: 'outside the shell' } });
  arms.push([
    'a route declared unreachable is listed with its reason, not counted as measured',
    declared.measured.length === 0 &&
      declared.unreachable.length === 1 &&
      declared.unreachable[0].reason === 'outside the shell',
  ]);
  const gap = judge(['/', '/devices'], { '/': 'home' });
  arms.push([
    'a route in neither column is MISSING',
    gap.missing.length === 1 && gap.missing[0] === '/devices',
  ]);
  const malformed = judge(['/x'], { '/x': { reason: 'wrong key' } });
  arms.push([
    'an entry that is neither a page nor a reason is MISSING, not silently counted',
    malformed.missing.length === 1,
  ]);
  for (const [name, ok] of arms) console.log(`  ${ok ? 'PASS' : 'FAIL'}  ${name}`);
  const blind = arms.filter(([, ok]) => !ok);
  if (blind.length) {
    console.error(`\nSELF-TEST FAILED: ${blind.map(([n]) => n).join('; ')}`);
    process.exit(2);
  }
  console.log('self-test: 4 of 4 arms');
  process.exit(0);
}

const routes = routesIn(APP).sort();
const book = JSON.parse(readFileSync(MAP, 'utf8'));
const { measured, unreachable, missing } = judge(routes, book.mapping ?? {});
console.log(
  `route coverage: ${routes.length} route(s) in src/app, ${measured.length} measured by a harness page, ` +
    `${unreachable.length} declared unreachable, ${missing.length} missing from the map`,
);
for (const { route, reason } of unreachable) console.log(`  NOT MEASURED  ${route} - ${reason}`);
if (missing.length) {
  console.error(
    `\n✖ ${missing.length} route(s) are in neither column of apps/web/harness/target-size-pages.json:\n  ` +
      `${missing.join('\n  ')}\n` +
      'Map each one to the harness page that renders it, or declare it unreachable with a reason. A route in ' +
      'neither column is a screen the product ships and nothing has ever looked at.',
  );
  process.exit(1);
}
console.log(
  `route coverage OK: every route is measured or named as not measured (${unreachable.length} declared)`,
);
