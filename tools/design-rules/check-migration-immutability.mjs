#!/usr/bin/env node
/**
 * A MIGRATION FILE IS WRITTEN ONCE. THIS IS THE BUILD-TIME HALF OF THAT RULE.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, 2026-12-20: `20261217001200_audit_chain_position_at_commit.sql` was
 * edited in place three times after release - `03a7a1e4` moved the append's advisory lock from
 * transaction-scoped to session-scoped, `73e2a28d` qualified the anchor's constraint name, a numbering
 * pass touched it again. The runner keys its ledger on the file's STEM, so a database that applied that
 * stem before an edit never re-ran it: fresh installs got the fixed functions and every existing install
 * kept the bodies from before. `check-upgrade-path` found it by comparing an upgraded database's catalogs
 * with a fresh one's.
 *
 * WHY THIS EXISTS BESIDE THE LEDGER HASH. The runner now records the sha256 of the file it applied and
 * reports a mismatch in the run's own result - and it must REPORT rather than refuse, because the app
 * update that carries the edit is the same one asking to boot: a hard mismatch keeps a pharmacy from
 * starting at all. So the ledger makes drift visible on every start, and only a commit-time check stops
 * the edit being made. That is this file. Prevention and detection, in the two places they belong.
 *
 * THE RULE IS GIT'S OWN HISTORY, which is the only place the edit is visible: a file under
 * `supabase/migrations` may not be MODIFIED after the commit that created it. `--diff-filter=M` names
 * exactly those commits. A rename shows as R, not M, and the upgrade gate's ledger comparison is what
 * covers renames.
 *
 * THE ELEVEN THAT ALREADY EXIST are recorded once, in `migration-modifications.allow.json`, as
 * "already edited before this gate existed". They are a TRIAGE LIST, not a permission: each one is a
 * change that reached fresh installs and did not reach upgrades, and each needs the question the audit
 * chain asked - does a database that applied the pre-edit version behave differently? A twelfth edit
 * fails, and so does a recorded count that no longer matches, because a stale exception is a gate lying
 * in the safe direction.
 *
 * WHAT IT COMPARES: the statements, not the bytes. Transaction-control lines (BEGIN, COMMIT, ROLLBACK,
 * START TRANSACTION, END) are removed from both sides before the comparison, because the runner provides
 * the transaction and a file that carries its own makes the migration non-atomic - removing them is a
 * repair, not a change of behaviour, and every statement still runs in the same order.
 *
 * WHAT IT CANNOT SEE: an edit made inside the same commit that created the file, and whether a repair
 * migration exists for an edit already recorded. The first is what the ledger hash reports at runtime.
 * It also cannot see a rewrite that keeps every statement - a file reordered, or reformatted top to
 * bottom, is not an edit under this rule; nor is a change to a comment.
 *
 * USAGE
 *   node tools/design-rules/check-migration-immutability.mjs             the rule
 *   node tools/design-rules/check-migration-immutability.mjs --inventory every edited file with its commits
 *   node tools/design-rules/check-migration-immutability.mjs --plant     prove it fails on a modified file
 */

import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const DIR = 'supabase/migrations';
const ALLOW = join(HERE, 'migration-modifications.allow.json');

const argv = process.argv.slice(2);
const flag = (name) => argv.includes(name);

function git(args, cwd = ROOT) {
  return execFileSync('git', args, { cwd, encoding: 'utf8' }).trim();
}

function migrationsAtHead(cwd = ROOT) {
  return git(['ls-tree', '-r', '--name-only', 'HEAD', DIR], cwd)
    .split('\n')
    .filter((f) => f.endsWith('.sql'));
}

/**
 * TRANSACTION CONTROL IS NOT A STATEMENT, SO A COMMIT THAT ONLY MOVED IT IS NOT AN EDIT.
 *
 * What this rule means to protect is the set of statements a database executes. `BEGIN;` and `COMMIT;`
 * are the runner's business, not the file's - the runner provides the transaction, and a file that
 * carries its own makes the migration non-atomic (its COMMIT ends the runner's transaction). Removing
 * them from a file is therefore a repair, not a change of behaviour: every statement still runs, in the
 * same order, against any database.
 *
 * Measured 21 Dec 2026: `20261220000500_privacy_permission_codes.sql` lost its own BEGIN;/COMMIT; in
 * 4ce59440 and this gate called it an edit - correctly under a byte comparison, wrongly under the rule
 * it exists to enforce. Under the comparison below that commit is invisible and the eleven-entry
 * triage list stays closed.
 *
 * WHAT IT CANNOT SEE, stated rather than discovered: a file rewritten from top to bottom with the same
 * statements is not an edit under this rule; nor is a change in comments, blank lines or statement
 * order. A statement that changed - a column, a grant, a default, a function body - still reds, and
 * that is the whole subject.
 */
const TRANSACTION_CONTROL =
  /^\s*(BEGIN(\s+(WORK|TRANSACTION))?|COMMIT(\s+(WORK|TRANSACTION))?|ROLLBACK(\s+(WORK|TRANSACTION))?|START\s+TRANSACTION|END)\s*;?\s*$/i;

function statementsOnly(text) {
  // WHAT A DATABASE NEVER EXECUTES IS NOT AN EDIT. This function used to remove BEGIN/COMMIT and nothing
  // else, while the header above promised that "a change in comments, blank lines or statement order" was
  // not an edit either. 2470ccf renamed a file and updated the one `--` comment that named it, and this
  // gate called that an edit against a zero record: the sentence and the code had drifted apart, which is
  // the defect this gate exists to catch. Comments are stripped here, and so are blank lines and
  // per-line indentation, so a reformat is not an edit.
  //
  // A DOLLAR-QUOTED BODY IS A STATEMENT, not a comment: `--` inside a function body is arithmetic, and
  // stripping it would hide a real change inside a function. So the scanner tracks dollar quotes and
  // single-quoted literals, and only a `--` or `/*` outside both is a comment.
  const lines = [];
  let inBlock = false;
  let dollar = null;
  for (const line of text.split('\n')) {
    let kept = '';
    let i = 0;
    while (i < line.length) {
      if (inBlock) {
        const end = line.indexOf('*/', i);
        if (end === -1) {
          i = line.length;
          break;
        }
        inBlock = false;
        i = end + 2;
        continue;
      }
      if (dollar) {
        const end = line.indexOf(dollar, i);
        if (end === -1) {
          kept += line.slice(i);
          i = line.length;
          break;
        }
        kept += line.slice(i, end + dollar.length);
        i = end + dollar.length;
        dollar = null;
        continue;
      }
      const c = line[i];
      if (c === "'") {
        let j = i + 1;
        while (j < line.length) {
          if (line[j] === "'") {
            if (line[j + 1] === "'") {
              j += 2;
              continue;
            }
            break;
          }
          j++;
        }
        kept += line.slice(i, j + 1);
        i = j + 1;
        continue;
      }
      if (c === '/' && line[i + 1] === '*') {
        inBlock = true;
        i += 2;
        continue;
      }
      if (c === '-' && line[i + 1] === '-') break;
      if (c === '$') {
        const tag = /^\$[A-Za-z_0-9]*\$/.exec(line.slice(i));
        if (tag) {
          dollar = tag[0];
          kept += tag[0];
          i += tag[0].length;
          continue;
        }
      }
      kept += c;
      i++;
    }
    lines.push(kept);
  }
  return lines
    .map((line) => line.trim())
    .filter((line) => line.length > 0 && !TRANSACTION_CONTROL.test(line))
    .join('\n');
}

function blobAt(rev, file, cwd) {
  try {
    return git(['show', `${rev}:${file}`], cwd);
  } catch {
    return null;
  }
}

function modifications(cwd = ROOT) {
  const counts = {};
  for (const file of migrationsAtHead(cwd)) {
    const log = git(['log', '--format=%h %cs %s', '--diff-filter=M', '--', file], cwd);
    const commits = log ? log.split('\n').filter(Boolean) : [];
    // An edit counts only when the statements changed. A commit that moved BEGIN;/COMMIT; around, or
    // that only touched comments or blank lines, is not an edit of the file's subject.
    counts[file] = commits.filter((line) => {
      const sha = line.split(' ')[0];
      const before = blobAt(`${sha}^`, file, cwd);
      const after = blobAt(sha, file, cwd);
      if (before === null || after === null) return true; // creation or deletion: not our call to drop
      return statementsOnly(before) !== statementsOnly(after);
    });
  }
  return counts;
}

function plant() {
  // A REAL REPOSITORY, because the rule IS git's history: a fixture that fakes the log would prove the
  // comparison and not the instrument.
  const dir = mkdtempSync(join(tmpdir(), 'migration-immutability-'));
  try {
    git(['init', '-q'], dir);
    git(['config', 'user.email', 'plant@example.com'], dir);
    git(['config', 'user.name', 'plant'], dir);
    mkdirSync(join(dir, DIR), { recursive: true });
    writeFileSync(join(dir, DIR, '20260101000000_plant.sql'), 'SELECT 1;\n');
    // Two more files, for the other direction: one that loses its own BEGIN;/COMMIT; and one that gains
    // them. Neither changes a statement, so neither may be reported - if either is, the normaliser is
    // not doing its job.
    writeFileSync(
      join(dir, DIR, '20260101000100_plant_txn_removed.sql'),
      'BEGIN;\nSELECT 1;\nCOMMIT;\n',
    );
    writeFileSync(join(dir, DIR, '20260101000200_plant_txn_added.sql'), 'SELECT 1;\n');
    // And a fourth for the case 2470ccf actually hit: a comment-only edit. It changes no statement, so it
    // may not be reported. A `--` inside a dollar-quoted body IS part of a statement, and that file is
    // here too: the scanner must keep it, so a change to it must still be reported.
    writeFileSync(
      join(dir, DIR, '20260101000300_plant_comment.sql'),
      '-- created for the plant\nSELECT 1;\n',
    );
    writeFileSync(
      join(dir, DIR, '20260101000400_plant_dollar_body.sql'),
      'CREATE FUNCTION plant() RETURNS int AS $$\nSELECT 1 - -1; -- inside the body\n$$ LANGUAGE sql;\n',
    );
    writeFileSync(join(dir, 'untouched.sql'), 'SELECT 1;\n');
    git(['add', '-A'], dir);
    git(['commit', '-qm', 'create'], dir);
    writeFileSync(join(dir, DIR, '20260101000000_plant.sql'), 'SELECT 2;\n');
    writeFileSync(join(dir, DIR, '20260101000100_plant_txn_removed.sql'), 'SELECT 1;\n');
    writeFileSync(
      join(dir, DIR, '20260101000200_plant_txn_added.sql'),
      'BEGIN;\nSELECT 1;\nCOMMIT;\n',
    );
    writeFileSync(
      join(dir, DIR, '20260101000300_plant_comment.sql'),
      '-- renamed in a comment, statements untouched\nSELECT 1;\n',
    );
    writeFileSync(
      join(dir, DIR, '20260101000400_plant_dollar_body.sql'),
      'CREATE FUNCTION plant() RETURNS int AS $$\nSELECT 2 - -1; -- inside the body\n$$ LANGUAGE sql;\n',
    );
    git(['add', '-A'], dir);
    git(['commit', '-qm', 'edit in place'], dir);
    const found = modifications(dir);
    const planted = Object.entries(found).filter(([, commits]) => commits.length > 0);
    const statementEdit =
      planted.length === 2 &&
      planted.some(([f]) => f.endsWith('20260101000000_plant.sql')) &&
      planted.some(([f]) => f.endsWith('20260101000400_plant_dollar_body.sql'));
    const txnRemoved = (found[`${DIR}/20260101000100_plant_txn_removed.sql`] ?? []).length === 0;
    const txnAdded = (found[`${DIR}/20260101000200_plant_txn_added.sql`] ?? []).length === 0;
    const commentOnly = (found[`${DIR}/20260101000300_plant_comment.sql`] ?? []).length === 0;
    const ok = statementEdit && txnRemoved && txnAdded && commentOnly;
    console.log(
      `${ok ? 'SELF-TEST PASS' : 'SELF-TEST FAIL'}  a statement edit is reported ` +
        `(${statementEdit ? 'yes' : 'NO'}), a BEGIN;/COMMIT; removal is not ` +
        `(${txnRemoved ? 'yes' : 'NO - the normaliser is not running'}), and a BEGIN;/COMMIT; addition is not ` +
        `(${txnAdded ? 'yes' : 'NO - the normaliser is not running'}), a comment-only edit is not ` +
        `(${commentOnly ? 'yes' : 'NO - comments are being compared'}), and a change inside a ` +
        `dollar-quoted body still is (it is in the two above)`,
    );
    if (!ok) console.log(`  reported: ${planted.map(([f]) => f).join(', ') || 'nothing'}`);
    return ok ? 0 : 1;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function main() {
  if (flag('--plant')) return plant();

  // A SHALLOW CLONE CANNOT ANSWER THIS QUESTION, AND PASSING IS THE WORST THING IT COULD DO.
  // `modifications()` compares each migration with the commit that created it. In a depth-1 clone there is
  // no such commit, so it found nothing to compare and PASSED - on the one gate whose job is to catch an
  // edit that never runs. Measured 23 Dec 2026: it passed in CI's shallow checkout while failing on the
  // same commit in a full clone, and the edit it missed was that day's licence fix. The population here is
  // history, so a shallow clone is a population the gate cannot measure, and it says so and refuses.
  let shallow = 'false';
  try {
    shallow = git(['rev-parse', '--is-shallow-repository']);
  } catch {
    shallow = 'unknown';
  }
  if (shallow !== 'false') {
    console.error(
      `NOT MEASURED  history is shallow here (${shallow}), so immutability cannot be checked. ` +
        'Fetch the full history (actions/checkout with fetch-depth: 0, or git fetch --unshallow) - ' +
        'a comparison this gate did not make is not a clean tree.',
    );
    return 78;
  }

  if (!existsSync(ALLOW)) {
    console.error(
      `COULD NOT RUN  ${ALLOW} is missing, so there is no record of which files may be edited.`,
    );
    return 2;
  }
  const allow = JSON.parse(readFileSync(ALLOW, 'utf8')).files ?? {};
  let found;
  try {
    found = modifications();
  } catch (error) {
    console.error(
      `COULD NOT RUN  git history is not readable here: ${String(error.message).split('\n')[0]}`,
    );
    return 2;
  }
  const files = Object.keys(found);
  if (!files.length) {
    console.error(
      `REFUSING  no .sql file under ${DIR} at HEAD - an empty subject set is not a clean tree.`,
    );
    return 2;
  }

  const modified = files.filter((f) => found[f].length > 0);
  const allowed = Object.keys(allow);
  let failures = 0;
  let stale = 0;

  for (const file of modified) {
    const commits = found[file];
    const recorded = allow[file] ?? 0;
    if (commits.length > recorded) {
      failures += 1;
      console.error(
        `✖ ${file} edited after it was created: ${commits.length} edit(s) against ${recorded} recorded`,
      );
      for (const c of commits.slice(recorded)) console.error(`    ${c}`);
      console.error(
        '  The runner keys its ledger on the file stem, so an edit never runs on a database that',
      );
      console.error(
        '  applied the stem before it. Ship a new migration that re-creates the object.',
      );
    } else if (commits.length < recorded) {
      stale += 1;
      console.error(
        `✖ ${file} records ${recorded} edit(s) and has ${commits.length} - lower the record in this commit`,
      );
    }
  }
  for (const file of allowed) {
    if (!files.includes(file)) {
      stale += 1;
      console.error(`✖ ${file} is recorded and is not a migration at HEAD - remove its line`);
    }
  }

  if (flag('--inventory')) {
    for (const file of modified) {
      console.log(`${found[file].length} ${file}`);
      for (const c of found[file]) console.log(`    ${c}`);
    }
  }

  console.log(
    `migrations: ${files.length} file(s) at HEAD, ${modified.length} edited after creation, ` +
      `${allowed.length} recorded as already edited before this gate existed`,
  );
  if (failures) {
    console.error(
      `FAIL  ${failures} migration file(s) edited beyond what is recorded; ${stale} stale record(s)`,
    );
    return 1;
  }
  if (stale) {
    console.error(
      `STALE  ${stale} record(s) no longer match the history - lower them in this commit`,
    );
    return 3;
  }
  console.log(
    `PASS  every migration at HEAD is as it was created, except the ${allowed.length} recorded`,
  );
  return 0;
}

process.exit(main());
