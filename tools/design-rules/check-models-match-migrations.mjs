#!/usr/bin/env node
// The ORM and the schema are two hand-maintained lists. Twice in one night they disagreed in the same tree: a merge
// resolution took one side of operations.py and dropped four attributes, and ReturnItem was then found missing two
// more (condition, stock_disposition) that its own migration creates and its own service writes. Neither direction
// fails a type check - it fails at runtime, as an AttributeError or an "invalid keyword argument".
//
// THIS GATE IS TWO RUNS. The rule (exit 0 required) and the plant (exit 1 required, with one planted column in each
// direction). A gate that cannot fail is not a gate: if the plant comes back green, this reports a red about the
// instrument, not about the tree.
//
// Unit of measurement: modelled tables compared, and columns exempt by kind (generated, trigger-maintained).
// A red names the table and the column, in the direction that is broken.
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(here, '../..');
const API = resolve(REPO, 'apps/api');
const CHECKER = resolve(API, 'scripts/check_models_match_migrations.py');

const argv = process.argv.slice(2);
const opt = (name) => {
  const i = argv.indexOf(`--${name}`);
  return i === -1 ? undefined : argv[i + 1];
};

const candidates = [
  opt('python'),
  process.env.PHARMAOS_API_PYTHON,
  'python3.12',
  'python3',
  'python',
].filter(Boolean);
const hasSqlalchemy = (python) => {
  try {
    execFileSync(python, ['-c', 'import sqlalchemy'], { stdio: ['ignore', 'pipe', 'pipe'] });
    return true;
  } catch {
    return false;
  }
};
const python = candidates.find(hasSqlalchemy);

if (!python) {
  console.error(
    'NOT MEASURED check-models-match-migrations: no interpreter with sqlalchemy (tried ' +
      candidates.join(', ') +
      ')',
  );
  console.error('  This is a red, not a skip: an unmeasured schema/ORM comparison cannot pass.');
  process.exit(78);
}

if (!existsSync(CHECKER)) {
  console.error(`FAIL check-models-match-migrations: ${CHECKER} does not exist`);
  process.exit(1);
}

const run = (args) => {
  try {
    const stdout = execFileSync(python, [CHECKER, ...args], {
      cwd: API,
      encoding: 'utf8',
      env: { ...process.env, PYTHONPATH: resolve(API, 'src') },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    return { code: 0, stdout };
  } catch (error) {
    return { code: error.status ?? 1, stdout: `${error.stdout ?? ''}${error.stderr ?? ''}` };
  }
};

const rule = run([]);
process.stdout.write(rule.stdout);
if (rule.code !== 0) {
  console.error(
    'FAIL check-models-match-migrations: the ORM and the migrations disagree (see the lines above)',
  );
  process.exit(1);
}

const plant = run(['--plant']);
const directions = [
  'created by the migrations and absent from the model - planted_missing_column',
  'on the model and created by no migration - planted_extra_column',
];
const missing = directions.filter((line) => !plant.stdout.includes(line));
if (plant.code !== 1 || missing.length > 0) {
  console.error('FAIL check-models-match-migrations: the plant did not fire');
  console.error(
    `  plant exit code ${plant.code} (expected 1); missing direction(s): ${missing.length ? missing.join('; ') : 'none'}`,
  );
  process.stdout.write(plant.stdout);
  process.exit(1);
}

console.log(
  '  plant: both directions fire (a column missing from the model, a column created by no migration)',
);
