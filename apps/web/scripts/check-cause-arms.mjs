#!/usr/bin/env node
/**
 * A string that crosses a boundary is matched by contract or not at all.
 *
 * The API raises its refusal causes as string literals in licensing/recovery.py. The screen switches on
 * its own vocabulary through CAUSE_ALIASES in src/lib/api.ts. When the two disagreed, `chain` and
 * `store_ahead_of_chain` fell through asCause into 'unknown', and a damaged chain rendered the STORE
 * acceptance panel - the wrong act, on the one screen whose whole job is to offer the right act once.
 * `unknown` is a default that swallows exactly this class of mismatch, so it cannot be the thing that
 * discovers it. This gate compares the two sets and fails on any server cause with no arm.
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const repo = join(here, '..', '..', '..');

const serverPath = join(repo, 'apps', 'api', 'src', 'pharmaos_api', 'licensing', 'recovery.py');
const clientPath = join(here, '..', 'src', 'lib', 'api.ts');

const server = readFileSync(serverPath, 'utf8');
const client = readFileSync(clientPath, 'utf8');

// TWO WAYS A CAUSE CROSSES THIS BOUNDARY, SO THE GATE READS BOTH. `_cause_refusal` raises one as
// a refusal, and `_cause_snapshot` RETURNS one as the state a flagged device loads with - the
// second path is how `store_wiped` reached the screen on 2026-12-26 with no arm, and a gate that
// only watched the first path would have called that mapped.
const serverCauses = [
  ...[...server.matchAll(/_cause_refusal\(\s*"([a-z_]+)"/g)].map((m) => m[1]),
  ...[...server.matchAll(/"cause":\s*"([a-z_]+)"/g)].map((m) => m[1]),
];

const aliasesBlock = client.slice(
  client.indexOf('const CAUSE_ALIASES'),
  client.indexOf('const asCause'),
);
if (aliasesBlock === '') {
  console.error(
    'check:cause-arms - CAUSE_ALIASES not found in src/lib/api.ts; the gate cannot see the mapping.',
  );
  process.exit(2);
}
const clientCauses = new Set([...aliasesBlock.matchAll(/^\s{2}([a-z_]+):/gm)].map((m) => m[1]));

// Causes that answer a FORM FIELD rather than describe the flag: the person typed the wrong number
// into the acceptance confirm, and that belongs beside the field, not in a cause panel. Listed here
// explicitly so a new field-level cause is a decision, not a silent pass.
const FIELD_LEVEL = new Set(['confirmation_mismatch']);

const uniqueServer = [...new Set(serverCauses)].filter((c) => !FIELD_LEVEL.has(c)).sort();
const missing = uniqueServer.filter((cause) => !clientCauses.has(cause));

if (uniqueServer.length === 0) {
  console.error(
    'check:cause-arms - no causes found in recovery.py; the pattern has drifted and the gate is blind.',
  );
  process.exit(2);
}

if (missing.length > 0) {
  console.error(
    'check:cause-arms - the API can raise these causes and the screen has no arm for them:',
  );
  for (const cause of missing) console.error(`  - ${cause}`);
  console.error(
    'Add each to CAUSE_ALIASES in src/lib/api.ts, mapping it to the panel that answers it.',
  );
  process.exit(1);
}

console.log(
  `check:cause-arms - ${uniqueServer.length} server cause(s), all mapped: ${uniqueServer.join(', ')}`,
);
