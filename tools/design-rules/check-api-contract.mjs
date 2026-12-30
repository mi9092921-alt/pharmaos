#!/usr/bin/env node
/**
 * THE COMMITTED CONTRACT MUST BE WHAT THE API DECLARES NOW.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, 2026-12-19: `apps/web/harness/api-contract.json` is generated and
 * committed, and the exporter could not run at all - `_variants` called `.get` on a schema node that was
 * a boolean (`additionalProperties: true` is legal JSON Schema) and died with `AttributeError: 'bool'
 * object has no attribute 'get'`. So the artifact had not been regenerable, 14 routes had drifted from
 * the API, and `fixture-contract.test.ts` compared fixtures against a document about a server that no
 * longer existed. It stayed green because the thing it compared against existed.
 *
 * A COMMITTED SNAPSHOT PLUS A COMPARISON TEST IS TWO SOURCES OF TRUTH, and the snapshot wins by default
 * because it is the one on disk. So this gate does not compare two files: it asks the API to build the
 * contract in memory and to say whether the committed bytes are what it just built.
 *
 * NO DATABASE, DELIBERATELY. The API's own `test_the_exported_contract_is_not_stale` makes the same
 * assertion and is the stronger place for it, but it sits inside a suite that refuses to start without
 * TEST_DATABASE_URL - which is why the drift was invisible wherever that suite did not run. Building the
 * contract from `app.openapi()` needs no connection, so this gate runs anywhere a Python with fastapi
 * exists.
 *
 * THREE OUTCOMES: NOT RUN (no interpreter that can import fastapi), FAIL (STALE, or the exporter raised),
 * PASS (the committed bytes are the ones the API builds now, and the exporter's coverage line is printed
 * so a green says what it compared).
 *
 *   node tools/design-rules/check-api-contract.mjs [--python PATH]
 */
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const API = resolve(ROOT, 'apps/api');
const SCRIPT = resolve(API, 'scripts/export-harness-contract.py');
const argv = process.argv.slice(2);
const flag = (n) => {
  const i = argv.indexOf(`--${n}`);
  return i >= 0 ? argv[i + 1] : undefined;
};

const candidates = [
  flag('python'),
  process.env.PHARMAOS_PYTHON,
  resolve(API, '.venv/bin/python'),
  'python3',
  'python',
].filter(Boolean);

// THE PROBE IS THE APP, NOT JUST FASTAPI. `import fastapi` succeeds on a Python that cannot import
// this app at all - 3.10 has no `datetime.UTC`, and the API's floor is 3.12 - and the exporter then
// dies with an ImportError that reads like a stale contract. A gate that reports FAIL for a tree it
// could not read is the defect this programme keeps finding, so the probe is the app itself and a
// candidate that fails it is a NOT RUN with its own reason.
const probe = (p) => {
  if (p.includes('/') && !existsSync(p)) return { ok: false, why: 'not present' };
  const r = spawnSync(
    p,
    ['-c', 'import sys; sys.path.insert(0, "src"); import pharmaos_api.main'],
    {
      cwd: API,
      encoding: 'utf8',
    },
  );
  if (r.status === 0) return { ok: true };
  const err =
    `${r.stderr || ''}`.trim().split('\n').filter(Boolean).pop() || 'did not import the app';
  return { ok: false, why: err.slice(0, 120) };
};
const tried = candidates.map((p) => ({ p, ...probe(p) }));
const usable = tried.find((t) => t.ok)?.p;

if (!usable) {
  for (const t of tried) console.log(`  ${t.p}: ${t.why}`);
  console.log(
    `NOT RUN  no Python that can import the API app, so the committed contract was not checked against it. ` +
      `This is not a pass: the artifact is a snapshot until this runs. Install the API into a 3.12 ` +
      `interpreter (uv pip install -e apps/api) or point PHARMAOS_PYTHON at one.`,
  );
  process.exit(2);
}

const run = spawnSync(usable, [SCRIPT, '--check'], { cwd: API, encoding: 'utf8' });
const out = `${run.stdout || ''}${run.stderr || ''}`.trim();
for (const line of out.split('\n')) if (line.trim()) console.log(`  ${line.trim()}`);

if (run.status === 0) {
  console.log(`PASS  apps/web/harness/api-contract.json is what the API builds now (${usable})`);
  process.exit(0);
}
console.log(
  `FAIL  the committed contract is not what the API declares - regenerate it and update the fixtures ` +
    `and the web types together (${usable}, exit ${run.status})`,
);
process.exit(1);
