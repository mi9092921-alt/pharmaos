#!/usr/bin/env node
/**
 * A STATE ASSERTS STRUCTURE; THE SCORER ASSERTS COPY. A LITERAL THE PRODUCT ALSO OWNS PINS THE WRONG THING.
 *
 * THE DEFECT THIS WAS WRITTEN FROM, 2026-12-20: the roles lane's `R1manager` went RED because it asserted
 * the old words of a redundant-grant label - so the state failed precisely when the sentence became true,
 * and the only way to get it green was to revert the improvement. That is the fourth face of the
 * fixture-literal family tonight (the shortages `== 1`, the roles `rows.length === 3`, the about
 * `14/08/2027`), and it is the nastiest, because it teaches a lane to undo a fix.
 *
 * WHAT A STATE SHOULD DO INSTEAD: assert that a row carries a label, that two rows carry different labels,
 * that a count includes what it should - and read the wording from the dictionary at run time rather than
 * embedding it. Then a copy improvement cannot break a state, and a state cannot go green on wrong copy
 * either, because it never claimed anything about the copy.
 *
 * SO THIS CHECKS ONE MECHANICAL THING: a string literal in a harness state file that is ALSO a value in the
 * product's dictionary. A literal the product owns is always the wrong thing to pin - if the sentence
 * changes, the state breaks; if the sentence is wrong, the state agrees with it.
 *
 * WHAT IT DOES NOT CHECK: whether a literal that is NOT in the dictionary is a copy decision or a test id
 * (it cannot tell), whether an assertion reads the dictionary correctly, or anything about the rendered
 * pixels. It is a "this looks like product copy" check, not a translation check.
 *
 * THE SECOND DIRECTION, ADDED 2026-12-22. The detector asked one question: is this literal inside a dictionary
 * value? A state pinning the WHOLE sentence was caught, and one pinning a FRAGMENT was caught, and the most
 * common real leak fell between them - a dictionary sentence plus what the screen composes around it:
 * «إجمالي المبيعات (شامل الضريبة) (ج.م)» is reports.gross_sales plus the unit the tile appends, and it breaks on
 * a copy change exactly as the sentence does. Containment is read both ways now, and a literal that CONTAINS a
 * dictionary value is a pin on that entry plus the composed part, reported by name:
 *
 *   ✖ harness/states/misc.mjs pins "إجمالي المبيعات (شامل الضريبة) (ج.م)" - reports.gross_sales plus " (ج.م)"
 *
 * A FINDING NAMES THE SENTENCE AND THE KEY, NEVER A COUNT. "15 pins" is a number a lane baselines; "this
 * sentence, this entry" is a line somebody fixes.
 *
 * AND THE DICTIONARY KEY IS NOT PART OF A PIN'S IDENTITY, 2026-12-22. The record used to be keyed by
 * file|dictionary-key|literal, and when several entries carry one value the detector kept the LAST one in the
 * file - so a lane adding analytics.gross_sales beside cashier.total_sales re-attributed every recorded
 * «إجمالي المبيعات» pin without changing a word of the state, and the gate went red on a tree where nothing it
 * judges had moved (812b14c, measured that day). Alphabetical order would survive that one commit and break on
 * the next key that sorts earlier. So a pin is identified by THE FILE AND THE SENTENCE ON DISK, and which entry
 * supplied the value is a fact about the dictionary that belongs in the finding - "matches cashier.total_sales
 * or analytics.gross_sales" - not in the record.
 *
 * TWO TESTS, AND THE FIRST ONE LOOKED FINISHED. The property that decides whether a literal is compared was
 * first read off its own line, and that found 8 composed pins where the truth was 15: a state builds its
 * sentence on one line (const tiles = ['...']) and filters by it on the next, so seven of the fifteen the rule
 * exists for were invisible, on a gate that reported a clean number. The property now also reads the assert
 * body the harness evaluates, which is the comparison those literals are part of. A rule that measures its
 * population has to measure the population it was written for.
 *
 * THE GUARD ON THAT DIRECTION IS A PROPERTY, NOT A LIST OF FIELD NAMES. Containment alone fired on ten English
 * `reason:` strings the moment it was measured on 2026-12-22 - prose that happens to contain a dictionary word
 * ("...mobile, notifications"). A field list would grow, and a `note:` or a bare label would slip past it, so the
 * rule is the property underneath: A LITERAL THAT IS NEVER COMPARED TO THE DOM AND NEVER PASSED TO A MATCHER IS
 * DOCUMENTATION, whatever it is called, and documentation is not a pin. With that property and the gate's own
 * Arabic population, the second direction reads 15 pins and no prose.
 *
 * A LOOKUP KEYED ON RENDERED COPY IS A PIN WHATEVER ITS SYNTAX - a literal, a regex, or a predicate. The rule is
 * about the OBJECT of the lookup, not its shape: /بعد إغلاق هذا الدرج/.test(body) breaks when that sentence
 * improves exactly as a pinned literal does, and leaving regexes out would mean the next lane writes it as a
 * regex and the gate stays silent. Regexes keyed on Arabic copy are their own finding, and the fix is the same:
 * read the wording from the dictionary, or match a stable attribute.
 *
 * A RECORDED PIN CARRIES ITS OWNER, 2026-12-22. The record is a debt list, and a debt whose entry says
 * "5 POS banner lookups" is a list someone reads and moves past; one that says which lane converts it and what
 * the conversion needs is a list that gets worked. So every composed pin and every regex on copy in the record
 * has an `owners` entry, and the gate FAILS on a recorded one that has none - debt without an owner is not a
 * debt, it is a number.
 *
 * WHAT IS STILL A NAMED GAP, NOT A PASS: 71 Arabic literals in states are composed copy the dictionary does not
 * own as ONE value - «غيّر الفترة من الحقلين», «آخر ختم عند القيد 1,188». They cannot be translated, because there
 * is nothing for a translator to find. The gate names them (class `unowned`, listed with `--inventory`) instead
 * of folding them into "neither". Converting them is a copy-ownership job of its own, not a state-file edit.
 *
 * USAGE
 *   node tools/design-rules/check-state-copy-literals.mjs
 *   node tools/design-rules/check-state-copy-literals.mjs --inventory
 *   node tools/design-rules/check-state-copy-literals.mjs --plant
 */

import { mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const STATES = join(ROOT, 'apps/web/harness/states');
const DICT = join(ROOT, 'apps/web/src/lib/i18n.ts');

const argv = process.argv.slice(2);
const flag = (name) => argv.includes(name);

function dictionaryValues(path = DICT) {
  const text = readFileSync(path, 'utf8');
  const values = new Map();
  // 'key': 'value'  and  'key': "value"  - the dictionary's own shape, one entry per line.
  for (const m of text.matchAll(/'([^']*\.[^']*)':\s*'((?:[^'\\]|\\.)*)'/g)) {
    const value = m[2].replace(/\\'/g, "'");
    if (value.trim().length >= 8 && !value.includes('{')) values.set(value.trim(), m[1]);
  }
  for (const m of text.matchAll(/'([^']*\.[^']*)':\s*"((?:[^"\\]|\\.)*)"/g)) {
    const value = m[2];
    if (value.trim().length >= 8 && !value.includes('{')) values.set(value.trim(), m[1]);
  }
  return values;
}

// A PIN IS A LITERAL THE HARNESS WILL COMPARE TO WHAT THE SCREEN RENDERS. That is a fact about the
// descriptor's kind, not about the shape of the line, and this gate used to have no way to ask it: it
// counted every 8+ character literal that equalled a dictionary value, so a permission group id called
// "notifications" and an aria-label selector built out of a whole sentence counted as pinned copy.
//
// The first attempt at this asked the line instead - a literal is a pin when its own line compares it -
// and it was measured and rejected before it shipped: whole sentences fell from 201 to 93 against 192
// recorded, because a `pattern:` value is asserted by the harness on a line of its own with no
// comparison on it, and 99 real pins would have gone quiet. A quieter gate is the defect this gate
// exists to catch, so the rule now reads the position, in this order:
//
//   1. SELECTOR  the literal is handed to something that looks an element up, or it is written in a
//                selector syntax itself (querySelector, getByLabel, [aria-label=, css=, type=, text=).
//                A selector is not copy: it finds a control, it is not compared to what is drawn.
//   2. ID        a bare token - no whitespace, ASCII only - is a key or an identifier, never a
//                sentence. Product copy that happens to be one ASCII word is not pinned here; the
//                dictionary's Arabic sentences are the population this gate exists for.
//   3. PIN       everything else that equals or sits inside a dictionary sentence.
//
// A literal that lands in none of them is counted as neither, and the three counts still add up to
// the file's literals, so nothing is dropped silently.
const SELECTOR_CALL =
  /(querySelector|querySelectorAll|getByLabel|getByRole|getByText|locator|elementFromPoint)\s*\([^)]*$/;
const SELECTOR_SYNTAX =
  /\[aria-|aria-label=|css=|type=input|type=select|select=|text=\S|data-tab=|data-testid=/;
const IDENTIFIER = /^[\x20-\x7E]+$/;
// THE PROPERTY, NOT A FIELD LIST. A literal on a line that reads rendered text or hands itself to a matcher is
// compared; anything else is documentation. `pattern:` is here because a duplicate declaration is matched
// against the screen by the harness on a line of its own, which is why a line-only rule was rejected before.
const COMPARED_LINE =
  /textContent|innerText|\.includes\(|\.indexOf\(|\.startsWith\(|\.endsWith\(|\.test\(|\.match\(|pattern\s*:|===|!==/;
// THE POPULATION THIS GATE DECLARES IS ARABIC COPY. The class-2 note above already says so for identifiers; the
// second direction needs the same statement, or it fires on English prose that quotes a dictionary word.
const arabicDominant = (value) => {
  const letters = value.match(/[A-Za-z\u0600-\u06FF]/g) ?? [];
  const arabic = value.match(/[\u0600-\u06FF]/g) ?? [];
  return letters.length > 0 && arabic.length / letters.length >= 0.5;
};
// A REGEX IS A LOOKUP TOO. Only a pattern carrying Arabic can be keyed on this product's copy; the line has to
// read rendered text, which is what keeps a division sign or a URL out of the population.
// A JS REGEX LITERAL, as it appears in source: a slash, then a body made of escaped characters, of
// character classes, or of any character that is not a slash, a backslash or a newline, then a slash
// and its flags.
//
// This was `[^/\\\n[|\\.|\[(?:...` - a character class with a stray `|` inside it, and one unmatched
// paren, so the FILE DID NOT PARSE. Three gates went down with it (this one, harness-parses and the
// register, because the last two parse every harness module), and the shape is the one this register
// keeps finding: a member that cannot be read was being counted by the two gates that report on
// parseability while the gate that would have measured it reported nothing at all.
const REGEX_LITERAL = /\/((?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\\\n])+)\/[gimsuy]*/g;

/**
 * EVERY KEY THAT CARRIES A VALUE, not the last one read. Two entries with the same sentence are one sentence to
 * a state and a finding may name both; neither is the pin's identity.
 */
function dictionaryKeys(path = DICT) {
  const text = readFileSync(path, 'utf8');
  const byValue = new Map();
  const add = (value, key) => {
    const v = value.trim();
    if (v.length < 8 || v.includes('{')) return;
    if (!byValue.has(v)) byValue.set(v, new Set());
    byValue.get(v).add(key);
  };
  for (const m of text.matchAll(/'([^']*\.[^']*)':\s*'((?:[^'\\]|\\.)*)'/g))
    add(m[2].replace(/\\'/g, "'"), m[1]);
  for (const m of text.matchAll(/'([^']*\.[^']*)':\s*"((?:[^"\\]|\\.)*)"/g)) add(m[2], m[1]);
  return byValue;
}

function literalsIn(file) {
  const text = readFileSync(file, 'utf8');
  const out = [];
  // THE ASSERT IS THE COMPARISON. A literal inside the body the harness evaluates is compared to the screen
  // even when its own line only puts it in an array: the next line filters by it. A literal outside every
  // assert and on a line that reads no text is documentation, whatever field it sits in.
  const spans = [...text.matchAll(/assert:\s*`([\s\S]*?)`/g)].map((m) => [
    m.index + m[0].indexOf('`') + 1,
    m.index + m[0].length - 1,
  ]);
  for (const m of text.matchAll(/(['"`])((?:[^'"`\\\n]|\\.)*)\1/g)) {
    const value = m[2].replace(/\\'/g, "'").replace(/\\"/g, '"').trim();
    if (value.length < 8) continue;
    const lineStart = text.lastIndexOf('\n', m.index) + 1;
    const lineEnd = text.indexOf('\n', m.index);
    const before = text.slice(lineStart, m.index);
    const line = text.slice(lineStart, lineEnd === -1 ? text.length : lineEnd);
    let kind = 'pin';
    if (SELECTOR_CALL.test(before) || SELECTOR_SYNTAX.test(value) || SELECTOR_SYNTAX.test(line))
      kind = 'selector';
    else if (IDENTIFIER.test(value) && !/\s/.test(value)) kind = 'id';
    out.push({
      value,
      kind,
      line: line.trim().slice(0, 160),
      lineNo: text.slice(0, m.index).split('\n').length,
      compared: COMPARED_LINE.test(line) || spans.some(([a, b]) => m.index >= a && m.index <= b),
    });
  }
  return out;
}

/**
 * REGEXES KEYED ON RENDERED COPY. A pattern that carries Arabic and is tested against textContent/innerText/body
 * is the same pin as the sentence itself: it goes red when the sentence improves, and it cannot be translated
 * because the sentence lives in the state file. Reported by the pattern and the line it sits on.
 */
function regexesOnCopy(file) {
  const text = readFileSync(file, 'utf8');
  const out = [];
  for (const m of text.matchAll(REGEX_LITERAL)) {
    const pattern = m[1];
    if (!/[\u0600-\u06FF]/.test(pattern)) continue;
    const lineStart = text.lastIndexOf('\n', m.index) + 1;
    const lineEnd = text.indexOf('\n', m.index);
    const line = text.slice(lineStart, lineEnd === -1 ? text.length : lineEnd);
    if (!COMPARED_LINE.test(line)) continue;
    out.push({
      file: file.slice(ROOT.length + 1),
      pattern,
      lineNo: text.slice(0, m.index).split('\n').length,
      line: line.trim().slice(0, 160),
    });
  }
  return out;
}

function check(directory = STATES, dictPath = DICT) {
  const values = dictionaryValues(dictPath);
  const keysOf = dictionaryKeys(dictPath);
  const named = (value) => [...(keysOf.get(value) ?? [])].join(' or ');
  const files = readdirSync(directory)
    .filter((f) => f.endsWith('.mjs'))
    .map((f) => join(directory, f));
  const findings = [];
  const fragments = [];
  const composed = [];
  const unowned = [];
  const regexes = [];
  let literals = 0;
  let neither = 0;
  // Longest first, so a literal that contains two dictionary values is attributed to the sentence it is
  // mostly made of rather than to the shortest word inside it.
  const byLength = [...values.entries()].sort((a, b) => b[0].length - a[0].length);
  for (const file of files) {
    regexes.push(...regexesOnCopy(file));
    for (const entry of literalsIn(file)) {
      const literal = entry.value;
      literals += 1;
      if (entry.kind !== 'pin') {
        // A selector or an identifier: it is not compared to what the screen renders, so it cannot go
        // red on a copy change. Counted as neither and, with --kinds, printed with the class it landed in.
        if (flag('--kinds'))
          console.log(`  ${entry.kind}\t${file.slice(ROOT.length + 1)}\t${literal.slice(0, 70)}`);
        neither += 1;
        continue;
      }
      if (values.has(literal)) {
        findings.push({ file: file.slice(ROOT.length + 1), literal, keys: named(literal) });
        continue;
      }
      // A FRAGMENT OF A DICTIONARY SENTENCE GOES RED ON THE NEXT COPY CHANGE EXACTLY LIKE THE WHOLE ONE DOES.
      // The admin lane's setup assertions pinned «لم يكتمل الاستيراد», «أعد المحاولة», «حفظ الاسم» - real
      // product words, none of them a whole entry - and this gate passed over all three with none added. A
      // gate whose population is narrower than its name is the defect it exists to catch, sitting inside it.
      const owner = [...values.keys()].find((value) => value.includes(literal));
      if (owner) {
        fragments.push({
          file: file.slice(ROOT.length + 1),
          literal,
          owner,
          ownerKeys: named(owner),
        });
        continue;
      }
      // THE SECOND DIRECTION. A literal that CONTAINS a dictionary value is that sentence plus whatever the
      // screen composes around it. Guarded by the property above, so documentation is not a pin.
      if (arabicDominant(literal) && entry.compared) {
        const contains = byLength.find(([value]) => literal.includes(value));
        if (contains) {
          const [value] = contains;
          const composedPart = literal.replace(value, '').replace(/\s+/g, ' ').trim();
          composed.push({
            file: file.slice(ROOT.length + 1),
            literal,
            owner: value,
            ownerKeys: named(value),
            composed: composedPart,
            lineNo: entry.lineNo,
          });
          continue;
        }
        // COMPOSED COPY THE DICTIONARY DOES NOT OWN AS ONE VALUE. A gap with a name, not a pass.
        unowned.push({
          file: file.slice(ROOT.length + 1),
          literal,
          lineNo: entry.lineNo,
        });
        continue;
      }
      neither += 1;
    }
  }
  // A WALK THAT FINDS NOTHING MUST NOT REPORT A CLEAN TREE. An empty directory means the scan did not reach
  // the code - a moved path, a wrong root, a checkout without the app - and a zero here would be the most
  // reassuring number in the register. The floor is the count on the commit this gate landed on, minus room
  // for a real deletion; below it the gate refuses rather than passes.
  // THE FLOOR BELONGS TO THE TREE, NOT TO A FIXTURE. It was applied to every directory, so --plant -
  // which writes one file into a temporary directory to prove the gate catches a pin - hit the floor and
  // exited 78 instead of running. The self-test had not run since the floor landed: a guard that stops the
  // instrument's own proof is worse than the silence it was added for.
  const FLOOR = 15;
  if (directory === STATES && (files.length === 0 || files.length < FLOOR)) {
    console.error(
      `state copy literals: ${files.length} module(s) under ${directory}, floor is ${FLOOR} - refusing to report a clean tree, because a walk that finds nothing is a scan that did not reach the code`,
    );
    process.exit(78);
  }
  return {
    files: files.length,
    literals,
    findings,
    fragments,
    composed,
    unowned,
    regexes,
    neither,
  };
}

function inventoryLines(result, owners, ratchetPath) {
  const ownerCount = Object.keys(owners).length;
  const lines = [
    `record   ${ratchetPath}  ${ownerCount} owner entr${ownerCount === 1 ? 'y' : 'ies'} loaded`,
  ];
  for (const f of result.findings) lines.push(`pin      ${f.file}  ${f.keys}  ${f.literal}`);
  for (const f of result.composed)
    lines.push(
      `composed ${f.file}:${f.lineNo}  ${f.ownerKeys}  ${f.literal}  debt: ${owners[`${f.file}|${f.literal}`] ?? 'NEW'}`,
    );
  for (const r of result.regexes)
    lines.push(
      `regex    ${r.file}:${r.lineNo}  /${r.pattern}/  debt: ${owners[`${r.file}|/${r.pattern}/`] ?? 'NEW'}`,
    );
  for (const u of result.unowned) lines.push(`unowned  ${u.file}:${u.lineNo}  ${u.literal}`);
  return lines;
}

function plant() {
  // THREE FIXTURES, ONE PER DIRECTION, each written into a temporary directory and each required to be caught.
  // The dictionary is the real one, because a planted dictionary would prove the comparison and not the
  // instrument. A direction with no plant is a rule nobody has seen fire.
  const dir = mkdtempSync(join(tmpdir(), 'state-copy-literals-'));
  try {
    const real = check();
    const sample = real.findings[0]?.literal ?? dictionaryValues().keys().next().value;
    const arabic = [...dictionaryValues().entries()].find(([value]) =>
      /[\u0600-\u06FF]/.test(value),
    );
    const sentence = arabic?.[0] ?? sample;
    const quoted = (value) => `'${String(value).replace(/'/g, "\\'")}'`;

    // 1. THE WHOLE SENTENCE, compared on its own line.
    writeFileSync(
      join(dir, 'whole.mjs'),
      `export const s = { assert: \`(() => { const t = document.body.innerText; return { ok: t.includes(${quoted(sample)}) }; })()\` };\n`,
    );
    // 2. THE SENTENCE COMPOSED WITH THE UNIT THE SCREEN APPENDS - the direction added 2026-12-22.
    writeFileSync(
      join(dir, 'composed.mjs'),
      `export const s = { assert: \`(() => { const t = document.body.innerText; const tiles = [${quoted(`${sentence} (ج.م)`)}].filter((label) => t.includes(label)); return { ok: tiles.length === 1 }; })()\` };\n`,
    );
    // 3. A LOOKUP KEYED ON RENDERED COPY, IN A REGEX - the same pin in another syntax.
    writeFileSync(
      join(dir, 'regex.mjs'),
      `export const s = { assert: \`(() => { const body = document.body.innerText; return { ok: /${String(sentence).replace(/\//g, '\\/')}/.test(body) }; })()\` };\n`,
    );

    const planted = check(dir);
    const wholeCaught = planted.findings.length >= 1;
    const composedCaught = planted.composed.length >= 1;
    const regexCaught = planted.regexes.length >= 1;
    const caught = wholeCaught && composedCaught && regexCaught;
    console.log(
      `${wholeCaught ? 'caught' : 'NOT caught'}  a state pinning a dictionary sentence (${planted.findings[0]?.keys ?? 'no key'})`,
    );
    console.log(
      `${composedCaught ? 'caught' : 'NOT caught'}  a literal composed around one: ${planted.composed[0]?.ownerKeys ?? 'no key'} plus "${planted.composed[0]?.composed ?? ''}"`,
    );
    console.log(
      `${regexCaught ? 'caught' : 'NOT caught'}  a regex finding an element by rendered copy (${planted.regexes[0]?.pattern ?? 'no pattern'})`,
    );
    // THE DOCUMENTED FLAG IS EXERCISED HERE, NOT ONLY WRITTEN. Three diagnostics in one night were
    // broken in the path a comment told the reader to use and none of them had a check: --inventory
    // threw before printing, and once that was fixed it printed NEW for all 57 because it ran before
    // the record loaded. A flag nobody runs in a test is a flag nobody knows the state of.
    const recordPath = join(HERE, 'state-copy-literals.ratchet.json');
    const record = JSON.parse(readFileSync(recordPath, 'utf8'));
    const inventory = inventoryLines(real, record.owners ?? {}, recordPath);
    const named = inventory.filter(
      (line) => line.includes('debt: ') && !line.includes('debt: NEW'),
    );
    const inventoryOk = inventory.length > 1 && named.length > 0;
    console.log(
      `${inventoryOk ? 'caught' : 'NOT caught'}  --inventory runs and reads the record: ${inventory.length} line(s), ${named.length} naming an owner`,
    );
    const proven = caught && inventoryOk;
    console.log(
      `${proven ? 'SELF-TEST PASS' : 'SELF-TEST FAIL'}  ${proven ? 'all three directions fire and name what they caught, and the documented flag prints' : 'a direction did not fire or the documented flag printed nothing, so the rule it guards is unproven'}`,
    );
    return proven ? 0 : 1;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function main() {
  if (flag('--plant')) return plant();

  // Declared before the inventory branch below reads it: see the comment there.
  let owners = {};

  let result;
  try {
    result = check();
  } catch (error) {
    console.error(`COULD NOT RUN  ${String(error.message).split('\n')[0]}`);
    return 2;
  }
  if (!result.files) {
    console.error(
      `REFUSING  no state file under ${STATES} - an empty subject set is not a clean tree.`,
    );
    return 2;
  }

  for (const f of result.findings.slice(0, 12)) {
    console.error(`✖ ${f.file} pins "${f.literal.slice(0, 60)}" - the dictionary's ${f.keys}`);
  }
  if (result.findings.length > 12) console.error(`  ... and ${result.findings.length - 12} more`);
  // THE RECORDED ONES ARE DEBT, NOT NEWS. Read before the findings print so a passing run shows only what is
  // new; the population is in the counts line and every entry is named by --inventory.
  const ratchetPath = join(HERE, 'state-copy-literals.ratchet.json');
  const recordedOwners = (() => {
    try {
      return JSON.parse(readFileSync(ratchetPath, 'utf8')).owners ?? {};
    } catch {
      return {};
    }
  })();
  const unrecorded = (key) => !recordedOwners[key];
  const newComposed = result.composed.filter((f) => unrecorded(`${f.file}|${f.literal}`));
  const newRegex = result.regexes.filter((r) => unrecorded(`${r.file}|/${r.pattern}/`));
  // A COMPOSED PIN IS NAMED BY THE SENTENCE AND THE KEY, so the finding can be acted on without a second read.
  for (const f of newComposed.slice(0, 12)) {
    console.error(
      `✖ ${f.file}:${f.lineNo} pins "${f.literal.slice(0, 70)}" - the dictionary's ${f.ownerKeys} plus "${f.composed.slice(0, 30)}"`,
    );
  }
  if (newComposed.length > 12) console.error(`  ... and ${newComposed.length - 12} more composed`);
  for (const r of newRegex.slice(0, 12)) {
    console.error(
      `✖ ${r.file}:${r.lineNo} finds an element by a regex on rendered copy /${r.pattern.slice(0, 40)}/ - read the wording from the dictionary, or match a stable attribute`,
    );
  }
  if (newRegex.length > 12) console.error(`  ... and ${newRegex.length - 12} more regex(es)`);

  // A RATCHET, BECAUSE 245 SENTENCES ARE ALREADY PINNED ACROSS 18 FILES and a gate that starts red by
  // 245 is a gate nobody can use. The number recorded is today's population; it may only fall, and a run
  // that measures fewer fails as STALE so the record is lowered in the same commit. A new pin is a red.
  // A MAP, NOT A COUNT. The record used to be two numbers, `count` and `fragments`, and the gate
  // subtracted one from the other and printed the difference as "N new pin(s)". On 22 Dec that
  // produced a number nobody could reconcile: 130 fragments measured against 99 recorded was
  // reported as 31 new pins, while the pins themselves - compared by file, owner and literal
  // between the recording commit and the tree - were 32 added and 6 gone. A total cannot tell a new
  // pin from an old one, and it moves for reasons that are not pins: one pin that appears three
  // times, removed, and two new pins added, is a total that falls by one while two pins arrived.
  //
  // So the record is the pins, each with how many times it appears, and the sum of the map is the
  // total by construction: the printed numbers cannot disagree with the list again. A pin whose
  // count rose is a red; a pin whose count fell is STALE, and the record is lowered in the same
  // commit.
  // THE FILE AND THE SENTENCE ON DISK. Which dictionary entry supplied the value is printed in the finding
  // and never stored, so no dictionary edit can re-attribute a recorded pin.
  const keyOf = (f) => `${f.file}|${f.literal}`;
  const tally = (list) => {
    const m = new Map();
    for (const f of list) {
      const k = keyOf(f);
      m.set(k, (m.get(k) ?? 0) + 1);
    }
    return m;
  };
  const total = (m) => [...m.values()].reduce((a, b) => a + b, 0);
  let recordedWhole;
  let recordedFrag;
  let recordedComposed;
  let recordedRegex;
  try {
    const record = JSON.parse(readFileSync(ratchetPath, 'utf8'));
    if (
      !record.whole ||
      typeof record.whole !== 'object' ||
      !record.fragments ||
      typeof record.fragments !== 'object'
    ) {
      console.error(
        `COULD NOT RUN  ${ratchetPath} carries counts, not pins. A total cannot name a new pin; record the map.`,
      );
      return 2;
    }
    recordedWhole = new Map(Object.entries(record.whole));
    recordedFrag = new Map(Object.entries(record.fragments));
    // A record written before these classes existed carries neither map. Empty is the honest reading: the
    // first run after this change sees every composed pin as new, which is the point of adding the rule.
    recordedComposed = new Map(Object.entries(record.composed ?? {}));
    recordedRegex = new Map(Object.entries(record.regexOnCopy ?? {}));
    owners = record.owners ?? {};
  } catch {
    console.error(`COULD NOT RUN  ${ratchetPath} is missing, so there is no recorded population`);
    return 2;
  }

  // --inventory IS THE DOCUMENTED WAY TO SEE THE DEBT, AND IT HAS TO RUN WHERE THE RECORD IS LOADED.
  // It sat above the ratchet read, so it threw "Cannot access 'owners' before initialization" and
  // printed nothing - measured 24 Dec 2026 on dc728674, the first time anyone ran the flag the gate's
  // own message tells you to use. Declaring `owners` earlier made it run and print `debt: NEW` on all
  // 57 entries, because the record was still empty at that point: a list of unowned debt that is
  // actually a list of owners nobody looked up. It now runs after the load, which is the only place
  // the answer exists.
  if (flag('--inventory')) {
    for (const line of inventoryLines(result, owners, ratchetPath)) console.log(line);
  }

  const measuredWhole = tally(result.findings);
  const measuredFrag = tally(result.fragments);
  const measuredComposed = tally(result.composed);
  const regexKey = (r) => `${r.file}|/${r.pattern}/`;
  const tallyRegex = (list) => {
    const m = new Map();
    for (const r of list) m.set(regexKey(r), (m.get(regexKey(r)) ?? 0) + 1);
    return m;
  };
  const measuredRegex = tallyRegex(result.regexes);
  const compare = (measured, recorded) => {
    const added = [];
    const removed = [];
    for (const [k, n] of measured) {
      const r = recorded.get(k) ?? 0;
      if (n > r) added.push({ key: k, measured: n, recorded: r });
    }
    for (const [k, r] of recorded) {
      const n = measured.get(k) ?? 0;
      if (n < r) removed.push({ key: k, measured: n, recorded: r });
    }
    return { added, removed };
  };
  // DEBT WITHOUT AN OWNER IS NOT A DEBT. Checked before any pass is printed, so a recorded pin cannot sit in
  // the list as a number nobody is converting.
  const ownerless = [...measuredComposed.keys(), ...measuredRegex.keys()].filter(
    (k) => (recordedComposed.get(k) ?? 0) + (recordedRegex.get(k) ?? 0) > 0 && !owners[k],
  );
  if (ownerless.length && !flag('--record')) {
    console.error(
      `FAIL  ${ownerless.length} recorded pin(s) have no owner in the record. A debt list whose entries do not say who converts them is a number, not a debt.`,
    );
    for (const k of ownerless.slice(0, 12)) console.error(`  ${k}`);
    if (ownerless.length > 12) console.error(`  ... and ${ownerless.length - 12} more`);
    return 1;
  }
  const whole = compare(measuredWhole, recordedWhole);
  const frag = compare(measuredFrag, recordedFrag);
  const composedCmp = compare(measuredComposed, recordedComposed);
  const regexCmp = compare(measuredRegex, recordedRegex);

  // RE-RECORDING IS A REVIEWED ACT, NOT A FLAG THAT MAKES RED GO AWAY. --record writes the measured map
  // and prints every pin it adds, so a re-record after a change of population (the kind rule below) leaves
  // a list in the transcript instead of a number that moved. A run without it never writes.
  if (flag('--record')) {
    const map = (m) => Object.fromEntries([...m.entries()].sort(([a], [b]) => a.localeCompare(b)));
    writeFileSync(
      ratchetPath,
      `${JSON.stringify(
        {
          measured_at: new Date().toISOString().slice(0, 10),
          whole: map(measuredWhole),
          fragments: map(measuredFrag),
          composed: map(measuredComposed),
          regexOnCopy: map(measuredRegex),
          owners: Object.fromEntries(
            Object.entries(owners)
              .filter(([k]) => measuredComposed.has(k) || measuredRegex.has(k))
              .sort(([a], [b]) => a.localeCompare(b)),
          ),
        },
        null,
        2,
      )}\n`,
    );
    console.log(
      `RECORDED  ${total(measuredWhole)} whole sentence(s), ${total(measuredFrag)} fragment(s), ` +
        `${total(measuredComposed)} composed, ${total(measuredRegex)} regex on copy - ` +
        `${whole.added.length} added, ${whole.removed.length} gone, ${frag.added.length} fragment(s) added, ` +
        `${frag.removed.length} gone, ${composedCmp.added.length} composed added, ${regexCmp.added.length} regex added`,
    );
    if (whole.added.length || frag.added.length) show(whole.added.concat(frag.added), 'new', 40);
    if (composedCmp.added.length || regexCmp.added.length)
      show(composedCmp.added.concat(regexCmp.added), 'new', 40);
    return 0;
  }

  // A GATE THAT REPORTS ITS OWN COVERAGE IS A GATE WHOSE SILENCE CAN BE TRUSTED, and the fragment
  // population is reported beside the whole one for the reason it always was: a lane that pinned
  // «أعد المحاولة» got PASS and believed it.
  console.log(
    `state copy: ${result.files} state file(s), ${result.literals} literal(s) of 8+ characters: ` +
      `${total(measuredWhole)} whole sentence(s) the product owns (${total(recordedWhole)} recorded), ` +
      `${total(measuredFrag)} fragment(s) of one (${total(recordedFrag)} recorded), ` +
      `${total(measuredComposed)} composed pin(s) (${total(recordedComposed)} recorded), ` +
      `${total(measuredRegex)} regex(es) on rendered copy (${total(recordedRegex)} recorded), ` +
      `${result.unowned.length} unowned Arabic sentence(s), ${result.neither} neither`,
  );
  const show = (list, what, limit) => {
    for (const e of list.slice(0, limit)) {
      const at = e.key.indexOf('|');
      const file = e.key.slice(0, at);
      const literal = e.key.slice(at + 1);
      console.error(
        `  ${what} ${file} pins "${literal.slice(0, 60)}"` +
          (e.recorded ? ` (${e.measured} now, ${e.recorded} recorded)` : ''),
      );
    }
    if (list.length > limit) console.error(`  ... and ${list.length - limit} more`);
  };
  if (whole.added.length) {
    console.error(
      `FAIL  ${whole.added.length} new pin(s) of a sentence the product owns. A state that pins a`,
    );
    console.error(
      '      dictionary sentence goes red when the sentence improves. Assert the structure and read',
    );
    console.error('      the wording from the dictionary at run time.');
    show(whole.added, 'new', 12);
    return 1;
  }
  if (frag.added.length) {
    console.error(
      `FAIL  ${frag.added.length} new pin(s) of a FRAGMENT of a dictionary sentence. A fragment goes`,
    );
    console.error(
      '      red on the next copy change exactly like the whole sentence: assert the structure and',
    );
    console.error('      read the wording from the dictionary at run time.');
    show(frag.added, 'new', 12);
    return 1;
  }
  if (composedCmp.added.length) {
    console.error(
      `FAIL  ${composedCmp.added.length} new pin(s) of a sentence the product owns COMPOSED WITH SOMETHING AROUND IT.`,
    );
    console.error(
      '      A literal that contains a dictionary sentence breaks on the next copy change exactly as the',
    );
    console.error(
      '      sentence does: read the wording with window.say(key) and match the element by a stable attribute.',
    );
    show(composedCmp.added, 'new', 12);
    return 1;
  }
  if (regexCmp.added.length) {
    console.error(
      `FAIL  ${regexCmp.added.length} new lookup(s) keyed on rendered copy. A regex that finds an element by`,
    );
    console.error(
      '      the words on screen is a pin whatever its syntax: read the wording from the dictionary, or',
    );
    console.error('      match a stable attribute.');
    show(regexCmp.added, 'new', 12);
    return 1;
  }
  if (
    whole.removed.length ||
    frag.removed.length ||
    composedCmp.removed.length ||
    regexCmp.removed.length
  ) {
    if (whole.removed.length) show(whole.removed, 'gone', 12);
    if (frag.removed.length) show(frag.removed, 'gone', 12);
    if (composedCmp.removed.length) show(composedCmp.removed, 'gone', 12);
    if (regexCmp.removed.length) show(regexCmp.removed, 'gone', 12);
    console.error(
      `STALE  ${whole.removed.length + frag.removed.length + composedCmp.removed.length + regexCmp.removed.length} recorded pin(s) are gone - lower the record in this commit`,
    );
    return 3;
  }
  if (total(measuredComposed) || total(measuredRegex)) {
    console.log(
      `debt  ${total(measuredComposed)} composed pin(s) and ${total(measuredRegex)} regex(es) on copy are recorded, ` +
        `each with an owner (list them with --inventory). Recorded is not fixed.`,
    );
  }
  console.log(
    `PASS  no new state pins a sentence the product owns (${total(recordedWhole)} whole, ${total(recordedFrag)} fragment(s), ` +
      `${total(recordedComposed)} composed, ${total(recordedRegex)} regex(es) recorded, none added)`,
  );
  return 0;
}

process.exit(main());
