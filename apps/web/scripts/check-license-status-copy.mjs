#!/usr/bin/env node
/**
 * No licence state may render a sentence naming a cause it does not have.
 *
 * Runs on plain node (`node --experimental-strip-types`) with no node_modules,
 * like scripts/check-i18n.mjs: the copy rule is worth a gate that can run
 * anywhere, including a box that cannot install the web toolchain.
 *
 * Two directions, the same shape as the i18n gate:
 *   - every state maps to a key, and that key exists in BOTH dictionaries;
 *   - the expiry sentence is reachable ONLY from an actual expiry, and the
 *     sentences for the other read-only reasons never say "expired".
 */
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, '../src');

const {
  licenseStatusKey,
  readOnlyReason,
  READ_ONLY_EXPIRED,
  READ_ONLY_DEVICE_MISMATCH,
  READ_ONLY_CHAIN_SCHEMA,
} = await import(resolve(src, 'lib/license-status-copy.ts'));

const i18n = readFileSync(resolve(src, 'lib/i18n.ts'), 'utf8');
const failures = [];

/** The literal text of a key in the dictionary, or null when it is missing. */
function textOf(key) {
  const matches = [
    ...i18n.matchAll(new RegExp(`'${key.replace(/\./g, '\\.')}':\\s*'([^']*)'`, 'g')),
  ];
  if (matches.length < 2) return null; // one dictionary, or none: both are failures
  return matches[0][1];
}

const CASES = [
  { name: 'active', status: 'active', expect: 'settings.software_license.st_active' },
  { name: 'grace', status: 'grace', expect: 'settings.software_license.st_grace' },
  { name: 'unlicensed', status: 'unlicensed', expect: 'settings.software_license.st_unlicensed' },
  {
    name: 'read_only: expired',
    status: 'read_only',
    facts: {},
    expect: 'settings.software_license.st_read_only_expired',
    saysExpired: true,
  },
  {
    name: 'read_only: licence issued for another device',
    status: 'read_only',
    facts: { device_mismatch: true },
    expect: 'settings.software_license.st_read_only_device',
    saysExpired: false,
  },
  {
    name: 'read_only: record written by a newer build',
    status: 'read_only',
    facts: { diagnostic: 'chain_schema:3' },
    expect: 'settings.software_license.st_read_only_unknown_chain',
    saysExpired: false,
  },
  {
    name: 'read_only: reason not stated',
    status: 'read_only',
    facts: undefined,
    expect: 'settings.software_license.st_read_only_unspecified',
    saysExpired: false,
  },
  // THE WINDOW SELLS, AND IT IS NOT `active`. Its own sentence names the date, so the walk has to
  // carry it or a status that reaches a till would borrow the "activation required" key.
  {
    name: 'clock_correction',
    status: 'clock_correction',
    expect: 'settings.software_license.st_clock_correction',
  },
  { name: 'tamper', status: 'tamper', expect: 'errors.E-LIC-006' },
  { name: 'key_lost', status: 'key_lost', expect: 'errors.E-LIC-008' },
  { name: 'revoked', status: 'revoked', expect: 'errors.E-LIC-007' },
];

const EXPIRY_WORDS = [/expired/i, /\u0645\u0646\u062a\u0647/];

for (const c of CASES) {
  const key = licenseStatusKey(c.status, c.facts);
  if (key !== c.expect) {
    failures.push(`${c.name}: rendered ${key}, expected ${c.expect}`);
    continue;
  }
  const text = textOf(key);
  if (text === null) {
    failures.push(`${c.name}: ${key} is missing from one of the dictionaries`);
    continue;
  }
  const saysExpired = EXPIRY_WORDS.some((re) => re.test(text));
  if (c.saysExpired === false && saysExpired) {
    failures.push(`${c.name}: ${key} says the licence expired, and it has not`);
  }
  if (c.saysExpired === true && !saysExpired) {
    failures.push(`${c.name}: ${key} is an expiry but does not say so`);
  }
}

// The old single sentence must be gone: it is the one that named a cause it did
// not have, and leaving it in the dictionary leaves it reachable.
if (i18n.includes("'settings.software_license.st_read_only':")) {
  failures.push('the collapsed st_read_only sentence is still in the dictionary');
}

// Sanity: the reason helpers agree with the keys.
if (readOnlyReason('read_only', { device_mismatch: true }) !== READ_ONLY_DEVICE_MISMATCH) {
  failures.push('device mismatch is not recognised as its own reason');
}
if (readOnlyReason('read_only', { diagnostic: 'chain_schema:9' }) !== READ_ONLY_CHAIN_SCHEMA) {
  failures.push('an unknown chain schema is not recognised as its own reason');
}
if (readOnlyReason('read_only', {}) !== READ_ONLY_EXPIRED) {
  failures.push('an unstated read-only cause is not treated as expiry');
}
if (readOnlyReason('active', {}) !== null) {
  failures.push('a non-read-only state was given a read-only reason');
}

if (failures.length) {
  console.error(`license status copy: ${failures.length} problem(s)`);
  for (const f of failures) console.error(`  - ${f}`);
  process.exit(1);
}
console.log(`license status copy OK — ${CASES.length} states, each naming its own cause`);
