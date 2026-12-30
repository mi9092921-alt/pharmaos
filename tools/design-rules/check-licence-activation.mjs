#!/usr/bin/env node
// THE FIRST THING A PHARMACY DOES IS ACTIVATE ITS LICENCE, AND NOTHING CHECKED IT ON A FRESH DATABASE.
//
// On 2026-12-19 a fresh install could not activate: the clock-chain append built its DSN from
// settings.db_host/db_port, whose defaults are 127.0.0.1:5433, while DATABASE_URL pointed at 5432.
// Nothing listened on 5433, activation failed three times with failure_class=connection, and the
// message named neither the host nor the port. Every lane had run against a database on the default
// port, so the wall stood in front of the pilot pharmacy and nobody else.
//
// This row activates against a database on a port NOTHING ELSE USES, which is the only configuration
// that would have caught it. It is deliberately an activation and not a unit test of the DSN builder:
// the failure only appears when something dials.
//
// It cannot run on this box - the API suite needs python3.12 (apps/api/pyproject.toml) and this box has
// 3.10 - so it exits 78 and says so. A row that honestly reports it could not run is worth more than no
// row, because it stops the next person assuming it was checked.
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { resolvePython } from './python-interpreter.mjs';

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const API = resolve(REPO, 'apps/api');
const PORT = process.env.PHARMAOS_ACTIVATION_TEST_PORT ?? '55446';

const pyproject = readFileSync(resolve(API, 'pyproject.toml'), 'utf8');
const floor = (pyproject.match(/requires-python\s*=\s*"([^"]+)"/) ?? [])[1] ?? '(not declared)';
const { reported, atFloor } = resolvePython(floor);

if (!atFloor) {
  console.error(
    `FAIL check:licence-activation: COULD NOT RUN - no interpreter at the declared floor (requires-python "${floor}"); this box has ${reported}. ` +
      'The activation path cannot be exercised here, so this row refuses to report a verdict about it. It needs a database on a non-default port ' +
      `(${PORT}), built by the migrations alone, and a licence activated against it.`,
  );
  process.exit(78);
}

const interpreter = atFloor[0];
// THE DATABASE NAME CARRIES THE SUITE'S OWN MARKER. `pharmaos_activation_qa` does not contain
// `_qa_`, which is the substring apps/api/tests/conftest.py refuses to run without - so this gate
// named a database its own suite would not open, and could not have passed even with the test written.
const dsn = `postgresql://postgres@127.0.0.1:${PORT}/pharmaos_activation_qa_x`;
const tests = resolve(API, 'tests');
const candidate = ['test_license_activation_fresh.py', 'test_license_activation.py'].find((name) =>
  existsSync(resolve(tests, name)),
);
if (!candidate) {
  console.error(
    `FAIL check:licence-activation: COULD NOT RUN - there is no activation test to run on a non-default port. ` +
      `This row needs a test that applies the migrations to a database on ${PORT} and activates a licence against it; ` +
      'until one exists, nothing proves a fresh install can activate.',
  );
  process.exit(78);
}

// THE CLUSTER ON THE NON-DEFAULT PORT IS PART OF THE ROW, NOT A PRECONDITION SOMEBODY REMEMBERS.
// A gate that refuses to run because a server is absent on a port nothing else uses is a gate that
// abstains forever on every machine that did not set it up by hand - which is the state this row was
// in. The script that stands the QA cluster up takes the port, the data directory and the database as
// environment, so the row brings up its own and migrates it, and the test then finds a database built
// by the migrations alone.
const QA_CLUSTER = resolve(REPO, 'tools/preflight/qa-cluster.sh');
const clusterEnv = {
  ...process.env,
  PG_PORT: PORT,
  PG_DATA: process.env.PHARMAOS_ACTIVATION_PGDATA ?? '/tmp/pgdata-activation',
  PG_DB: 'pharmaos_activation_qa_x',
  QA_DATA_DIR: process.env.PHARMAOS_ACTIVATION_DATA_DIR ?? '/tmp/qa-data-activation',
  PYTHON: interpreter,
};
const portAnswers = () => {
  const probe = spawnSync('bash', ['-c', `exec 3<>/dev/tcp/127.0.0.1/${PORT}`], { timeout: 2000 });
  return probe.status === 0;
};
if (!portAnswers()) {
  const start = spawnSync('bash', [QA_CLUSTER, 'start'], { env: clusterEnv, encoding: 'utf8' });
  if (start.status !== 0) {
    console.error(
      `FAIL check:licence-activation: could not stand up the cluster on port ${PORT}: ${(start.stderr || start.stdout || '').trim().split('\n').slice(-2).join(' | ')}`,
    );
    process.exit(1);
  }
  const migrate = spawnSync('bash', [QA_CLUSTER, 'migrate'], { env: clusterEnv, encoding: 'utf8' });
  if (migrate.status !== 0) {
    console.error(
      `FAIL check:licence-activation: the cluster on port ${PORT} came up but the migrations did not apply: ${(migrate.stderr || migrate.stdout || '').trim().split('\n').slice(-2).join(' | ')}`,
    );
    process.exit(1);
  }
}

const run = spawnSync(interpreter, ['-m', 'pytest', `tests/${candidate}`, '-q'], {
  cwd: API,
  encoding: 'utf8',
  env: {
    ...process.env,
    PYTHONPATH: resolve(API, 'src'),
    TEST_DATABASE_URL: dsn,
    PHARMAOS_QA_PORT: PORT,
    PHARMAOS_DATA_DIR: clusterEnv.QA_DATA_DIR,
    PHARMAOS_ACTIVATION_DATA_DIR: clusterEnv.QA_DATA_DIR,
  },
});
const output = `${run.stdout ?? ''}${run.stderr ?? ''}`;
const passed = output.match(/(\d+) passed/);
if (run.status !== 0) {
  console.error(
    `FAIL check:licence-activation: the activation test against port ${PORT} exited ${run.status}. Last lines: ${output.trim().split('\n').slice(-3).join(' | ')}`,
  );
  process.exit(1);
}
if (!passed) {
  console.error(
    `FAIL check:licence-activation: it exited 0 but printed no "N passed", so this row cannot say how many activations it proved. Last lines: ${output.trim().split('\n').slice(-3).join(' | ')}`,
  );
  process.exit(1);
}
console.log(
  `check:licence-activation: ${passed[1]} activation test(s) passed against a database on port ${PORT} (non-default), built by the migrations alone`,
);
