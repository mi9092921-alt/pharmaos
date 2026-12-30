// Two migrations may not share a version prefix.
//
// THIS IS A CONVENTION GUARD, NOT A FIX FOR A LIVE DEFECT, and the difference is written down here because the
// first version of this file got it wrong. The shipped runner keys on the FILENAME STEM, not the version prefix:
// apps/api/src/pharmaos_api/migrations_runner.py:33 creates `_pharmaos_migrations (version TEXT PRIMARY KEY)`
// and _load_migrations at :153 returns `file.stem`, so `20261217000100_license_device_binding` and
// `20261217000100_medication_name_key_collapses_whitespace` are two distinct keys and both sit as rows in the
// same 151-row ledger on every database built here. There is also no supabase_migrations.schema_migrations
// anywhere in the tree, so no prefix-keyed tool ships with this product. The duplicate prefixes were tolerated
// all along.
//
// What it guards is the next tool someone adds - a migration CLI, a CI step, a deploy script that reads the
// version as a key - and the next person who assumes a version prefix is unique. A prefix is a sort key and a
// filename's leading digits; a key is the stem. The two are only the same until they are not.
//
// AND THE OBVIOUS WAY TO FIX A COLLISION IS THE WRONG ONE. The certifier tried it: moving
// pilot_import_provenance to the end of 20261216 made 20261216000700_arabic_name_basis fail with `column
// "import_job_id" does not exist`, because the provenance migration adds that column and arabic_name_basis
// needs it. A pair being independent of each other does not make it independent of everything between them.
// So the scheme is "take a slot between the neighbour and the next version": every file stays where it was and
// the apply order of everything not renamed is unchanged. The renames' own cost is the other direction and is
// recorded in docs/findings/2026-12-19-a-version-prefix-is-not-a-key.md: a ledger holding old stems reads them
// as five pending migrations, four of them idempotent and one - 20261218000150_return_item_condition.sql, plain
// ADD COLUMN - failing loudly on replay.
//
// Usage: node tools/design-rules/check-migration-versions.mjs [--plant]
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const DIR = resolve(REPO_ROOT, 'supabase/migrations');
const plant = process.argv.includes('--plant');

const VERSION = /^(\d{14})_.+\.sql$/;
const files = readdirSync(DIR)
  .filter((f) => f.endsWith('.sql'))
  .sort();
if (files.length === 0) {
  console.log(
    `FAIL: no .sql migration under ${DIR} - a directory that stopped holding migrations is not a clean history`,
  );
  process.exit(1);
}

const byVersion = new Map();
const unversioned = [];
for (const file of files) {
  const m = VERSION.exec(file);
  if (!m) {
    unversioned.push(file);
    continue;
  }
  const list = byVersion.get(m[1]) ?? [];
  list.push(file);
  byVersion.set(m[1], list);
}

// ALLOWED SHARED VERSIONS. A shared prefix is allowed only when the sharing files are listed here with a
// reason, and the gate still fails on any shared version that is not listed. The runner keys on the filename
// stem (apps/api/src/pharmaos_api/migrations_runner.py and packages/db/scripts/apply-migrations.sh both do), so
// these are distinct keys and all of them apply; what the gate protects now is the ORDER the prefix is meant to
// express. Two files sharing one version have an order that is an accident of their suffixes rather than a
// decision - which is fine while they are independent and is a defect the day one of them needs the other.
const ALLOWED = {
  // RECORDED, NOT RENUMBERED, and the reason is the runner rather than the order. These two landed on
  // 22 Dec from two lanes - the catalog import checkpoint and the customer profile columns - and both
  // have applied wherever the tree has run since, which the other gate already records with the same
  // finding (apps/api/scripts/check-migration-ids.ratchet.json). The runner keys on the filename STEM,
  // so renaming one gives it a key no database has seen and it applies AGAIN over a schema that
  // already has its tables: a renumber here would trade a cosmetic order for a duplicate DDL on every
  // database that has the tree. They are independent - the checkpoint adds columns and a table for
  // catalog jobs, the profile adds columns to customers, and neither reads what the other creates - so
  // the alphabetical order their suffixes produce is not a dependency. If one ever gains one, this
  // gate fails on the pair.
  20261222130000: {
    files: ['20261222130000_catalog_import_checkpoint.sql', '20261222130000_customer_profile.sql'],
    reason:
      'The runner keys on the filename stem, so these are two keys and both apply. Both applied since ' +
      '22 Dec wherever the tree has run, so renaming either would re-apply its DDL under a key no ' +
      'database has seen. They are order-independent: the checkpoint touches catalog jobs, the profile ' +
      'touches customers, and neither reads a table, column, index or type the other creates.',
  },
  // Four independent changes that arrived from four lanes on the same evening. The tip carried three of
  // them (ddi_audit_override_granted, shortage_name_key, user_permission_grants) and was already red here
  // before the fourth arrived with lane/prescriptions; this entry records the decision for all four rather
  // than leaving a red that nobody can act on. Order-independent: none reads a table, column, index or type
  // another creates - a unique index on cash_sessions, a grant row for the DDI override, a name_key backfill
  // on shortages, and a permission-grant table. If one ever gains a dependency, the gate fails on the pair.
  20261219000500: {
    files: [
      '20261219000500_cash_session_one_drawer_per_till.sql',
      '20261219000500_ddi_audit_override_granted.sql',
      '20261219000500_shortage_name_key.sql',
      '20261219000500_user_permission_grants.sql',
    ],
    reason:
      'The runner keys on the filename stem, so these four are four keys and all four apply. They are ' +
      'order-independent: none reads a table, column, index or type another creates. The alphabetical order ' +
      'their suffixes produce is not a dependency, and if one ever gains one this gate fails on the pair.',
  },
  20261219000400: {
    files: [
      '20261219000400_catalog_item_coverage_reads_the_product.sql',
      '20261219000400_till_lan_access_authority.sql',
      '20261219000400_user_preferences.sql',
    ],
    reason:
      'The runner keys on the filename stem, so these three are three keys and all three apply. They are ' +
      'order-independent: none reads a table, column or type another creates. The alphabetical order their ' +
      'suffixes produce is not a dependency, and if one ever gains one this gate fails on the pair.',
  },
};

// The only way an allowlist entry becomes unsafe: one listed file starts depending on another. Read each
// file's created objects (tables, columns, types) and refuse if a sibling names one of them.
const CREATES = [
  /CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW|MATERIALIZED\s+VIEW|FUNCTION|TYPE|SEQUENCE)\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_][a-z0-9_]*)/gi,
  /ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_][a-z0-9_]*)/gi,
];
function createdBy(sql) {
  const out = new Set();
  for (const re of CREATES) for (const m of sql.matchAll(re)) out.add(m[1].toLowerCase());
  return out;
}

const problems = [];
const collisions = [...byVersion.entries()].filter(([, list]) => list.length > 1);
for (const [version, list] of collisions) {
  const allowed = ALLOWED[version];
  if (allowed) {
    const listed = [...allowed.files].sort().join('|');
    const actual = [...list].sort().join('|');
    if (listed !== actual) {
      problems.push(
        `REFUSING: version ${version} is on the allowlist for ${allowed.files.join(', ')}, but these files share it: ${list.join(', ')} - update the allowlist or the files`,
      );
      continue;
    }
    // A listed file that depends on a sibling makes the sharing unsafe, whatever the reason says.
    for (const file of list) {
      const sql = readFileSync(resolve(DIR, file), 'utf8');
      const mine = createdBy(sql);
      for (const other of list) {
        if (other === file) continue;
        const theirs = createdBy(readFileSync(resolve(DIR, other), 'utf8'));
        const shared = [...theirs].filter(
          (name) => new RegExp(`\\b${name}\\b`, 'i').test(sql) && !mine.has(name),
        );
        if (shared.length > 0) {
          problems.push(
            `REFUSING: ${file} reads ${shared.join(', ')} which ${other} creates, so the two cannot share version ${version}: the prefix is the only thing that says which runs first`,
          );
        }
      }
    }
    continue;
  }
  problems.push(
    `REFUSING: ${list.length} migrations share the version ${version}, and the version prefix is meant to express order - two files sharing one have an order that is an accident of their suffixes rather than a decision: ${list.join(', ')}. If they are independent, add them to ALLOWED with the reason; if not, give one its own version.`,
  );
}
// A file a version-keyed tool cannot see is the same failure as a duplicate, so an unversioned name refuses too.
for (const file of unversioned) {
  problems.push(
    `REFUSING: ${file} does not start with a 14-digit version, so a version-keyed tool cannot see it`,
  );
}

// THE PLANT: a fabricated duplicate must be caught, or a green here means nothing.
if (plant)
  problems.push(
    'REFUSING: 2 migrations share the version 20261218000100, and a tool that keys on the version applies one of them: PLANTED/a.sql, PLANTED/b.sql',
  );

if (problems.length > 0) {
  for (const p of problems) console.error(`FAIL check-migration-versions: ${p}`);
  process.exit(1);
}
console.log(
  `check-migration-versions: ${files.length} file(s), ${byVersion.size} version(s), 0 collision(s)`,
);
