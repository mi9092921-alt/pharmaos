#!/usr/bin/env node
/**
 * A gate that examined nothing must not print PASS.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, 2026-12-19: check-field-association printed
 *   "field association: 0 unassociated label(s) in 0 file(s), ceiling 0"
 *   "field-association gate OK"
 * before AND after a fix that added four aria-labels. The purchases lane could not tell the broken tree
 * from the fixed tree by running it. The defect it missed was real and shipped: a notes field whose label
 * had no htmlFor, so a screen reader heard "edit text".
 *
 * "0 in 0 files" is the purest form of the class: the instrument reports the absence of a problem and the
 * absence of a subject in the same sentence. A gate that walked an empty set and a gate that walked
 * everything and found nothing print identically.
 *
 * WHAT THIS ASSERTS, and it is deliberately syntactic rather than clever:
 *
 *   1. A check that discovers its subjects by walking a directory must guard the empty result and exit
 *      non-zero, with a message saying what it looked for and found none of.
 *   2. Its subject count must reach the pass line. `0 unassociated in 412 file(s)` is a measurement;
 *      `0 in 0` is a shrug.
 *
 * WHAT IT CANNOT DO, named rather than hidden: it reads source, so it cannot tell whether the guard fires
 * on the right variable, and it does not judge a gate that gets its subjects from a fixed list rather
 * than a walk - a list that shrinks to nothing is the same defect with a different shape, and it is
 * caught only where the list is walked. It also says nothing about a gate that walks a directory, guards
 * the empty case, and still measures the wrong thing.
 *
 * USAGE
 *   node tools/design-rules/check-gate-subjects.mjs           the rule, over every check script
 *   node tools/design-rules/check-gate-subjects.mjs --audit   the list, with what each gate would print
 *   node tools/design-rules/check-gate-subjects.mjs --self-test
 * PROVED TO FIRE, 2026-12-19, on f0ee4984 - and it needed no plant, which is the strongest form. Run on this lane's
 * own tip it named two walking checks:
 *
 *   gate subjects: 76 check script(s), 32 that walk a directory
 *     FAIL apps/web/harness/check-fixture-money.mjs [check:fixture-money] walks a directory and never fails when it is empty
 *     FAIL apps/web/harness/check-dialog-reach.mjs [(no npm script)] walks a directory and never fails when it is empty
 *   FAIL  2 walking check(s) would report a clean tree from an empty one        exit 1
 *
 * Both were true. The first is another lane's file (accounts, landed at 9f9b03e4) and is pinned BY NAME in
 * gate-subjects.ratchet.json with the reason, rather than edited here. The second is this lane's own
 * check-dialog-reach and was guarded in the same commit that added the pin. A gate that finds a defect in its
 * author's own file on its first run after landing is the only evidence that matters about whether it works.
 *
 */
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve, relative } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');

const args = process.argv.slice(2);
const has = (f) => args.includes(f);

/** Every script a `check:*` npm script runs, plus the harness checks that have no npm script of their own. *
 * THE OTHER ARM: after the guard and the pin, the same run printed "PASS  every walking check fails on an empty
 * subject set (33 of 77 scripts walk, 1 pinned by name ...; 10 shell-out(s) have no NOT RUN branch, 10 pinned,
 * 0 new; 13 iterated list(s) are unguarded and unprinted ...)" and exited 0.
 */
function checkScripts() {
  const pkg = JSON.parse(readFileSync(join(ROOT, 'apps/web/package.json'), 'utf8'));
  const out = new Map();
  for (const [name, cmd] of Object.entries(pkg.scripts ?? {})) {
    if (!name.startsWith('check:')) continue;
    const m = cmd.match(/((?:\.\.\/\.\.\/|)(?:tools\/design-rules|scripts|harness)\/[\w.-]+\.mjs)/);
    if (!m) continue;
    out.set(relative(ROOT, resolve(ROOT, 'apps/web', m[1])), name);
  }
  for (const dir of ['apps/web/harness', 'apps/web/scripts']) {
    const abs = join(ROOT, dir);
    if (!existsSync(abs)) continue;
    for (const f of readdirSync(abs)) {
      if (!/^(check|sweep)-.*\.mjs$/.test(f)) continue;
      const rel = `${dir}/${f}`;
      if (!out.has(rel)) out.set(rel, '(no npm script)');
    }
  }
  return out;
}

/** The variable a walk lands in, and whether the file guards it against being empty. */
export function analyse(source) {
  const walkVar =
    /(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:walk|collect|list)\w*\s*\(/.exec(
      source,
    )?.[1] ??
    /(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*readdirSync\s*\(/.exec(source)?.[1] ??
    null;
  const walks = /readdirSync\s*\(|\bwalk\s*\(/.test(source);
  let guarded = false;
  if (walkVar) {
    const guard = new RegExp(
      `(!\\s*${walkVar}\\.length)|(${walkVar}\\.length\\s*(===|==|<|<=)\\s*[01]\\b)`,
    );
    // A NAMED FLOOR IS A STRONGER GUARD THAN A ZERO TEST, AND THE DETECTOR HAS TO BE ABLE TO TELL. It could
    // only see `=== 0` and `< 1`, so a gate that refuses below a floor of 60 - which catches a shrunken walk
    // as well as an empty one - was reported as unguarded, and the fix it asked for was a redundant zero test
    // beside the floor. That is a detector shaping the code it measures, which is the failure this register
    // exists to catch, one level up. The floor form is accepted on one condition: the constant has to be a
    // literal number above 1 in the file. A floor of 0 or 1 is a zero test wearing a name, and `length < 0`
    // can never fire at all.
    const floor = new RegExp(`${walkVar}\\.length\\s*(<|<=)\\s*([A-Z_][A-Z0-9_]*)`).exec(source);
    const floorValue = floor
      ? new RegExp(`(?:const|let|var)\\s+${floor[2]}\\s*=\\s*(\\d+)`).exec(source)?.[1]
      : undefined;
    const namedFloor = floorValue !== undefined && Number(floorValue) > 1;
    const nonsense = new RegExp(`${walkVar}\\.length\\s*<\\s*(0|1)\\b`).test(source);
    // A GUARD CAN ALSO BE A CALL. `const refusal = populationRefusal(all.length); if (refusal) process.exit(2)`
    // is the same fact written as a function, and a detector that only reads comparisons reports it as
    // unguarded - which is how the guards lane's own floor was flagged twice. So the third form is accepted:
    // the walked length is handed to a function, and the answer is acted on by an exit.
    const call = new RegExp(
      `(?:const|let|var)\\s+([A-Za-z_$][\\w$]*)\\s*=\\s*[A-Za-z_$][\\w$]*\\(\\s*${walkVar}\\.length`,
    ).exec(source);
    const calledGuard = Boolean(
      call &&
        new RegExp(
          `if\\s*\\(\\s*!?${call[1]}\\s*\\)[^{]*\\{[\\s\\S]{0,200}?process\\.exit`,
          's',
        ).test(source),
    );
    guarded = (guard.test(source) && !nonsense) || namedFloor || calledGuard;
  } else if (walks) {
    // A walk whose result is never named cannot be guarded by name; accept any zero-length test nearby, or a
    // length handed to a function whose answer is acted on by an exit - the call form, which is how a walk
    // assigned through a ternary (`const all = existsSync(dir) ? files(dir) : []`) guards itself.
    const genericCall =
      /(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*[A-Za-z_$][\w$]*\(\s*[A-Za-z_$][\w$]*\.length/.exec(
        source,
      );
    guarded =
      /(length\s*(===|==|<)\s*[01]\b)/.test(source) ||
      Boolean(
        genericCall &&
          new RegExp(
            `if\\s*\\(\\s*!?${genericCall[1]}\\s*\\)[^{]*\\{[\\s\\S]{0,200}?process\\.exit`,
            's',
          ).test(source),
      );
  }
  // The pass line: the last line that claims success.
  const lines = source.split('\n');
  const passIdx = lines
    .map((l, i) => (/PASS|gate OK|✓ no |\bOK\b/.test(l) ? i : -1))
    .filter((i) => i >= 0)
    .pop();
  const passLine = passIdx === undefined ? null : lines[passIdx].trim().slice(0, 160);
  // A denominator is a count of subjects: a number rendered beside a unit word, from a variable.
  const printsCount = passLine
    ? /(\$\{[^}]*\.length\}|\$\{[^}]*\bcount\b[^}]*\}|\$\{total\}|\d+ (file|page|node|pair|control|row|screen|key|sentence|element|source|symbol|test|dialog|table|frame)s?)/i.test(
        passLine,
      )
    : false;
  // ARM 2: a fixed list of subjects. It cannot be walked empty, but it can be EDITED empty, or edited down
  // one page at a time, and nothing about a green says which. So the list must either be guarded, printed
  // with its length, or derived from a file that owns the population.
  const lists = [];
  const arrayDecl = /(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*\[([^\]]{20,})\]/g;
  let m;
  while ((m = arrayDecl.exec(source))) {
    const items = [...m[2].matchAll(/'[^']{2,}'|"[^"]{2,}"/g)].length;
    if (items >= 2) lists.push(m[1]);
  }
  const splitDecl = /(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*'[^']{6,}'\s*\.split\(/g;
  while ((m = splitDecl.exec(source))) lists.push(m[1]);
  const derived =
    /readFileSync\([^)]*(\.json|pages|routes)/.test(source) ||
    /target-size-pages|route-coverage|\.json'\)/.test(source);
  // A SUBJECT LIST IS ONE THAT IS ITERATED. `const ORDER = ['asc','desc']` is a vocabulary, not a population;
  // a list that drives a `for (const x of LIST)` is what a gate measures, and it is what can shrink to
  // nothing while the green stays green. Narrowing to iterated lists is what keeps this arm off correct code.
  const iterated = lists.filter((name) =>
    new RegExp(`for\\s*\\(\\s*(?:const|let|var)\\s+[\\w$]+\\s+of\\s+${name}\\b`).test(source),
  );
  const listState = iterated.map((name) => {
    const guarded = new RegExp(
      `(!\\s*${name}\\.length)|(${name}\\.length\\s*(===|==|<|<=)\\s*[01]\\b)`,
    ).test(source);
    const printed = new RegExp(`\\$\\{[^}]*${name}\\.length[^}]*\\}`).test(source);
    return { name, guarded, printed };
  });
  const unguardedLists = listState.filter((l) => !l.guarded && !l.printed);
  // ARM 3: a check that shells out to a tool. A missing package then produces a crash, and a crash is loud -
  // it fails the gate and somebody looks. The dangerous shape is narrower: a script that captures the tool's
  // output and treats empty output as no findings, which is check-field-association's "0 in 0 file(s)" with a
  // subprocess in front of it. The rule is therefore syntactic and cheap: a script that spawns a tool must
  // contain a branch that says NOT RUN. It does not prove the branch is reached - that is nine runs with nine
  // packages removed, and they have not been done.
  //
  // THE SAME HONESTY APPLIES TO THE WALK GUARD ABOVE, AND IT IS THE SENTENCE A READER NEEDS: all three accepted
  // forms prove the branch is WRITTEN, not that it is REACHED. A guard behind a condition that is never true
  // passes this gate. Proving reach is a run with the directory emptied, which the guards lane's own six arms
  // do for its gate and nobody does for the other forty-three.
  const shellsOut = /spawnSync\s*\(|execSync\s*\(|execFileSync\s*\(/.test(source);
  const saysNotRun = /NOT RUN/.test(source);
  return {
    walkVar,
    walks,
    guarded,
    passLine,
    printsCount,
    lists,
    listState,
    unguardedLists,
    derived,
    shellsOut,
    saysNotRun,
  };
}

const scripts = checkScripts();
const rows = [];
for (const [rel, script] of scripts) {
  if (!existsSync(join(ROOT, rel))) continue;
  const source = readFileSync(join(ROOT, rel), 'utf8');
  rows.push({ rel, script, ...analyse(source) });
}

if (has('--self-test')) {
  const cases = [
    [
      'an unguarded walk is caught',
      analyse('const scanned = walk(SRC);\nconsole.log("gate OK");'),
      (r) => r.walks && !r.guarded,
    ],
    [
      'a guarded walk passes',
      analyse(
        'const scanned = walk(SRC);\nif (scanned.length === 0) process.exit(1);\nconsole.log("gate OK");',
      ),
      (r) => r.guarded,
    ],
    [
      'a negated guard counts',
      analyse(
        'const files = walk(SRC);\nif (!files.length) throw new Error("nothing");\nconsole.log("PASS");',
      ),
      (r) => r.guarded,
    ],
    [
      'a denominator in the pass line is seen',
      analyse(
        'const scanned = walk(SRC);\nif (!scanned.length) process.exit(1);\nconsole.log(`PASS 0 findings in ${scanned.length} files`);',
      ),
      (r) => r.printsCount,
    ],
    ['a bare PASS is not a denominator', analyse('console.log("PASS");'), (r) => !r.printsCount],
  ];
  let bad = 0;
  for (const [name, got, want] of cases) {
    const ok = want(got);
    if (!ok) bad++;
    console.log(`  ${ok ? 'ok  ' : 'FAIL'} ${name}`);
  }
  console.log(
    bad === 0
      ? `self-test PASS  ${cases.length} cases`
      : `self-test FAIL  ${bad} of ${cases.length}`,
  );
  process.exit(bad === 0 ? 0 : 1);
}

const walkers = rows.filter((r) => r.walks);
const unguarded = walkers.filter((r) => !r.guarded);
const noDenominator = rows.filter((r) => r.passLine && !r.printsCount);
const listy = rows.filter((r) => r.unguardedLists.length > 0);
const RATCHET = join(ROOT, 'tools/design-rules/gate-subjects.ratchet.json');
const pinnedShellOut = existsSync(RATCHET)
  ? (JSON.parse(readFileSync(RATCHET, 'utf8')).shellsOutWithoutNotRun ?? [])
  : [];
const shellOuts = rows.filter((r) => r.shellsOut && !r.saysNotRun);
const newShellOuts = shellOuts.filter((r) => !pinnedShellOut.includes(r.rel));
// THE WALKING ARM CAN BE PINNED TOO, AND ONLY BY NAME. It failed on two scripts on this tree: one was this lane's
// (check-dialog-reach, fixed in the same commit) and one is another lane's (check-fixture-money, which landed at
// 9f9b03e4). A gate that stays red on somebody else's file is a gate the next person switches off, so the pin
// exists to keep the red meaningful: named, dated, reported to the lane that owns it, and removable only when the
// walk is guarded.
const pinnedWalkers = existsSync(RATCHET)
  ? (JSON.parse(readFileSync(RATCHET, 'utf8')).walkingWithoutEmptyGuard ?? [])
  : [];
const newUnguarded = unguarded.filter((r) => !pinnedWalkers.includes(r.rel));
// ARM 2 AS A RATCHET THAT ONLY FALLS, AND FALLS BY NAME. Thirty checks iterate a declared list without
// guarding it against empty and without printing how many it read - thirty places where a check can measure
// nothing and report clean, which is the defect this whole gate exists for, sitting inside the gate's own
// report-only arm. It was report-only because a static scan cannot tell a population from a vocabulary, and
// that reasoning still holds: so the count does not fail, the LIST does. A new entry fails (a new list is a new
// question nobody answered), and an entry that has been fixed and left behind fails too (a ratchet that only
// holds is a budget nobody is spending down). Every fall is a named line removed in the commit that fixed it.
const pinnedLists = existsSync(RATCHET)
  ? (JSON.parse(readFileSync(RATCHET, 'utf8')).iteratedListsNotGuardedOrPrinted ?? [])
  : [];
const currentListKeys = listy.flatMap((r) =>
  r.unguardedLists.map((l) => `${r.rel}|${r.script}|${l.name}`),
);
const newLists = currentListKeys.filter((k) => !pinnedLists.includes(k));
const staleLists = pinnedLists.filter((k) => !currentListKeys.includes(k));

if (has('--audit')) {
  console.log(
    `check scripts: ${rows.length}, of which ${walkers.length} discover their subjects by walking a directory`,
  );
  console.log(`\nWOULD PRINT PASS ON AN EMPTY WALK (${unguarded.length}):`);
  for (const r of unguarded) console.log(`  ${r.rel}  [${r.script}]`);
  console.log(`\nFIXED SUBJECT LIST THAT IS NEITHER GUARDED NOR PRINTED (${listy.length}):`);
  for (const r of listy)
    console.log(`  ${r.rel}  [${r.script}]  ${r.unguardedLists.map((l) => l.name).join(', ')}`);
  console.log(`\nSHELLS OUT WITH NO NOT RUN BRANCH (${shellOuts.length}):`);
  for (const r of shellOuts)
    console.log(`  ${r.rel}  [${r.script}]${pinnedShellOut.includes(r.rel) ? '' : '   NEW'}`);
  console.log(`\nPASS LINE WITHOUT A DENOMINATOR (${noDenominator.length}):`);
  for (const r of noDenominator) console.log(`  ${r.rel}  [${r.script}]\n      ${r.passLine}`);
  process.exit(0);
}

console.log(
  `gate subjects: ${rows.length} check script(s), ${walkers.length} that walk a directory`,
);
for (const r of unguarded)
  console.log(
    `  ${pinnedWalkers.includes(r.rel) ? 'pinned' : 'FAIL'} ${r.rel} [${r.script}] walks a directory and never fails when it is empty`,
  );
// ARM 2 IS REPORT-ONLY, AND THAT IS A DECISION WITH EVIDENCE. Run over this tree it flags 12 lists that are
// iterated and neither guarded nor printed, and all 12 are vocabularies, not populations: `ORDER` is the sort
// direction order, `STATE`/`NEUTRAL` are contrast-pair names, `ROOTS`/`SOURCE_ROOTS`/`CHECK_DIRS` are
// directories whose emptiness arm 1 already catches at the walk, and `PLANTED`/`SOURCE_CASES`/`MUST_REFUSE`
// are self-test fixtures. A static scan cannot tell a population from a vocabulary, so a gate that failed on
// this arm would fail on correct code - which is how a guard gets switched off. The list is printed for
// review and the count is in the pass line; --strict-lists exits on it for the day each list carries a
// declaration saying which it is.
for (const r of listy) {
  const keys = r.unguardedLists.map((l) => `${r.rel}|${r.script}|${l.name}`);
  const isNew = keys.some((k) => newLists.includes(k));
  console.log(
    `  ${isNew ? 'FAIL' : 'pinned'} ${r.rel} [${r.script}] iterates a declared list and neither guards nor prints it: ${r.unguardedLists.map((l) => l.name).join(', ')}`,
  );
}
for (const key of staleLists) {
  console.log(
    `  STALE ${key} is pinned in gate-subjects.ratchet.json and no longer exists - remove its line in the same commit that fixed it, or the ratchet stops measuring`,
  );
}
for (const r of newShellOuts) {
  console.log(
    `  FAIL ${r.rel} [${r.script}] shells out to a tool and has no NOT RUN branch: an empty report from a missing package becomes a pass`,
  );
}
const failures =
  newUnguarded.length +
  newShellOuts.length +
  newLists.length +
  staleLists.length +
  (has('--strict-lists') ? listy.length : 0);
console.log(
  failures === 0
    ? `PASS  every walking check fails on an empty subject set (${walkers.length} of ${rows.length} scripts walk, ${pinnedWalkers.length} pinned by name in gate-subjects.ratchet.json and printed above); ${shellOuts.length} shell-out(s) have no NOT RUN branch, ${pinnedShellOut.length} pinned by name (${newShellOuts.length} new); ${currentListKeys.length} iterated list(s) unguarded and unprinted, ${pinnedLists.length} pinned by name in the same file (${newLists.length} new, ${staleLists.length} stale) - the two mechanisms in one pinned population, because they are the same question asked of a list and of a tool`
    : `FAIL  ${newUnguarded.length} unpinned walking check(s) would report a clean tree from an empty one (${pinnedWalkers.length} pinned), ${newShellOuts.length} new shell-out(s) with no NOT RUN branch, ${newLists.length} new iterated list(s) with no empty guard and no count, ${staleLists.length} pinned list(s) that no longer exist`,
);
process.exit(failures === 0 ? 0 : 1);
