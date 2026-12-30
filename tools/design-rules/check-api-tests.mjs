#!/usr/bin/env node
// THE BACKEND SUITE HAD NO ROW IN THE RUNNER, AND AN ABSENT ROW IS WORSE THAN A LYING ONE.
//
// On 2026-12-19 the release queue tried to run apps/api/tests/test_reports_m1.py after landing a
// reports patch, and could not: the module chain reaches
// apps/api/src/pharmaos_api/services/ddi_service.py:24, which does `from datetime import UTC` - a
// 3.11 name - and this box has python3.10. Twenty files under apps/api/src use it, so no amount of
// fixing test imports makes the suite importable there. The repo says what it needs:
// apps/api/pyproject.toml declares requires-python ">=3.12".
//
// The response was not to lower the product to the box. It is this row: a row that exists, declares
// the floor, and REFUSES GREEN when the suite did not run, naming which of the four preconditions
// failed - no interpreter at the floor, no PYTHONPATH, no TEST_DATABASE_URL, or a collection error.
// A skip is not a pass, and "the suite could not start" printed as nothing is how twenty tests were
// counted as coverage for weeks without ever executing.
//
// It also says WHERE the suite does run, read from the workflow in this tree rather than asserted,
// because a row that only ever fails on one box is honest but is not coverage.
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { hasModules, resolvePython } from './python-interpreter.mjs';

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const API = resolve(REPO, 'apps/api');

const pyproject = readFileSync(resolve(API, 'pyproject.toml'), 'utf8');
const floorMatch = pyproject.match(/requires-python\s*=\s*"([^"]+)"/);
if (!floorMatch) {
  console.error(
    'FAIL check:api-tests: apps/api/pyproject.toml declares no requires-python, so this gate cannot know which interpreter the suite needs. That is a red about the declaration, not the box.',
  );
  process.exit(1);
}
const floor = floorMatch[1];
const wanted = floor.replace(/[^0-9.]/g, '');
const { reported, atFloor } = resolvePython(floor);

// Where the suite runs, read from the tree.
const workflow = resolve(REPO, '.github/workflows/suite-windows.yml');
let wired = 'no suite-windows.yml in this tree, so nothing is declared to run it';
if (existsSync(workflow)) {
  const text = readFileSync(workflow, 'utf8');
  // The workflow does not pin python-version, and saying "not pinned" would misdescribe it: actions/
  // setup-python was removed on purpose (it timed out three times on a 1.53 MB archive), and the step
  // that replaced it resolves the runner's own 3.12 out of RUNNER_TOOL_CACHE and throws on anything
  // that does not report 3.12. That is a stricter pin than the field, so the row reads for it rather
  // than reporting its absence as a gap.
  const pin = text.match(/python-version:\s*['"]?([0-9]+\.[0-9]+)/);
  const resolves = /Resolve the runner's own Python 3\.12/.test(text);
  const trigger = /workflow_dispatch/.test(text)
    ? 'dispatched by hand'
    : 'triggered by the workflow';
  const how = pin
    ? `python-version ${pin[1]}`
    : resolves
      ? 'no setup-python: it resolves the runner own Python 3.12 out of RUNNER_TOOL_CACHE and throws on anything that does not report 3.12'
      : 'no interpreter pin and no resolver step found';
  wired = `the suite is wired in .github/workflows/suite-windows.yml (${how}, ${trigger}) on the self-hosted Windows runner, not on this box`;
}

if (!atFloor) {
  console.error(
    `FAIL check:api-tests: the backend suite did not run. apps/api/pyproject.toml declares requires-python "${floor}"; this box has ${reported}. ` +
      `The suite cannot be imported on an older interpreter - apps/api/src/pharmaos_api/services/ddi_service.py:24 imports UTC from datetime (3.11+), and 20 files under apps/api/src do the same - so this is a red about the box, not about the tests. ` +
      `${wired}. Until a ${wanted} interpreter runs it, the release gate cannot claim the backend tests pass.`,
  );
  process.exit(1);
}

const [interpreter] = atFloor;
// AN INTERPRETER WITHOUT THE DEPENDENCIES IS NOT AN INTERPRETER FOR THIS SUITE. uv's managed 3.12 has
// no site-packages of its own; the API's dependencies have to be installed into something. Saying which
// module is missing is the difference between "the box cannot run this" and "run one install command".
if (!hasModules(interpreter, ['sqlalchemy', 'pytest'])) {
  console.error(
    `FAIL check:api-tests: COULD NOT RUN - ${interpreter} ${atFloor[1]} is at the declared floor but cannot import sqlalchemy and pytest, so the suite would fail on import rather than on its assertions. ` +
      'Install the API into that interpreter (uv pip install -e apps/api, or a venv) and this row runs the suite. It will not report a pass for a suite it could not start.',
  );
  process.exit(78);
}
const env = { ...process.env, PYTHONPATH: resolve(API, 'src') };
const dsn = (process.env.TEST_DATABASE_URL ?? '').trim();
if (!dsn) {
  console.error(
    `FAIL check:api-tests: ${interpreter} ${atFloor[1]} is at the declared floor, but TEST_DATABASE_URL is unset, and apps/api/tests/conftest.py refuses to run without it rather than silently using a default database. ` +
      `The suite is wired in CI (${wired}); this row will not report a pass for a suite it could not start.`,
  );
  process.exit(1);
}

let output = '';
let status = 0;
try {
  output = execFileSync(interpreter, ['-m', 'pytest', 'tests', '-q'], {
    cwd: API,
    env,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  });
} catch (error) {
  output = `${String(error.stdout ?? '')}${String(error.stderr ?? '')}`;
  status = typeof error.status === 'number' ? error.status : 1;
}
const lastLines = output.trim().split('\n').slice(-3).join(' | ');
if (status !== 0) {
  console.error(
    `FAIL check:api-tests: ${interpreter} ${atFloor[1]} ran the suite and it exited ${status} - a collection error is not a skip. Last lines: ${lastLines}`,
  );
  process.exit(1);
}
const passed = output.match(/(\d+) passed/);
if (!passed) {
  console.error(
    `FAIL check:api-tests: the suite exited 0 but printed no "N passed", so this row cannot say how many tests ran. Output tail: ${lastLines}`,
  );
  process.exit(1);
}
console.log(
  `check:api-tests: ${passed[1]} test(s) passed on ${interpreter} ${atFloor[1]} against TEST_DATABASE_URL, ${lastLines}`,
);
