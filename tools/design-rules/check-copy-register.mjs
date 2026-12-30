#!/usr/bin/env node
/**
 * THE COPY'S REGISTER, AS A RULE.
 *
 * The product's voice is فصحى: a Z report, a licence screen and a drawer's reconciliation are formal
 * documents, and the same sentence has to read the same way on all of them. Two things are wrong under
 * ANY policy about dialect and are checked here without one:
 *
 *   1. A STRING THAT MIXES THE TWO. One key holding both «تعذر» and «مش» is two voices in one sentence.
 *   2. A STRING THAT GIVES ONE INSTRUCTION TWICE. Two retry imperatives in one key is a note someone
 *      left for themselves and shipped - measured on the cashier's failed-shift block, which said
 *      «أعد المحاولة» in the red line and «جرّب تاني» in the hint below it.
 *
 * And one thing that is wrong only by decision, which the ratchet holds: strings that are colloquial
 * throughout. There are 64 of them and the decision (2026-12-22) is to stop the bleeding now and
 * convert them as their screens come under review, rather than rewrite screens nobody is looking at.
 * The ratchet records each key with its text, so a NEW colloquial string fails and a CHANGED one fails
 * too - the recorded text is the fingerprint.
 *
 * USAGE
 *   node tools/design-rules/check-copy-register.mjs
 *   node tools/design-rules/check-copy-register.mjs --write-ratchet   record the current population
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const DICT = `${ROOT}apps/web/src/lib/i18n.ts`;
const RATCHET = `${ROOT}tools/design-rules/copy-register.ratchet.json`;

/**
 * LEXICAL DATA, NOT A RULE ABOUT THE CODEBASE - so a list is the right shape here, and each entry says
 * why it is on it. A marker added to silence a false positive is the way a gate starts shrinking to
 * fit; a marker added with its reason can be argued with. Every one below is a word that has no place
 * in فصحى prose, not a word that merely looks informal in English.
 */
const COLLOQUIAL = [
  'مش', // negation; فصحى says «لا» or «غير»
  'هت', // the future prefix in dialect; فصحى says «سـ» or «سوف»
  'عشان', // "because/for"; فصحى says «لأن» or «من أجل»
  'كده', // "like this"; فصحى says «هكذا»
  'اللي', // relative pronoun; فصحى says «الذي» / «التي»
  'اللى', // the same word spelled with the other common doubling
  'بتاع', // possessive; فصحى says «خاص بـ» or a construct
  'تاني', // "again/second"; فصحى says «مرة أخرى» or «الثاني»
  'ايه', // interrogative; فصحى says «ما»
  'فين', // "where"; فصحى says «أين»
  'لسه', // "still/yet"; فصحى says «لم يزل»
  'بقى', // "became/remains" as a filler; فصحى uses the verb it stands for
  'خلاص', // "done already"; فصحى says «انتهى»
  'دلوقتي', // "now"; فصحى says «الآن»
  'حاجة', // "thing"; فصحى says «شيء»
  'مفيش', // "there is none"; فصحى says «لا يوجد»
  'عايز', // "want"; فصحى says «أريد»
  'عاوز', // the same word, other spelling
];
const FORMAL = [
  'تعذر',
  'يجب',
  'يمكن',
  'يرجى',
  'إذا',
  'فإن',
  'الذي',
  'التي',
  'لا توجد',
  'أعد المحاولة',
];
const RETRY_IMPERATIVES = ['أعد المحاولة', 'جرّب تاني', 'جرب تاني', 'حاول مرة أخرى'];

/** Every `'key': 'value'` in the Arabic dictionary, first occurrence per key, concatenations joined. */
function arabicStrings(text) {
  const out = new Map();
  const re = /'([a-z][a-zA-Z0-9_.]*)':\s*\n?\s*((?:'(?:[^'\\]|\\.)*'\s*\+?\s*)+),/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    const key = m[1];
    const value = (m[2].match(/'(?:[^'\\]|\\.)*'/g) ?? []).map((s) => s.slice(1, -1)).join('');
    if (!/[\u0600-\u06FF]/.test(value)) continue;
    if (!out.has(key)) out.set(key, value.replace(/\s+/g, ' ').trim());
  }
  return out;
}

const strings = arabicStrings(readFileSync(DICT, 'utf8'));
if (strings.size === 0) {
  console.error('✖ read no Arabic strings from the dictionary - a pass would mean nothing');
  process.exit(2);
}

/**
 * WHOLE WORDS, NOT SUBSTRINGS.
 *
 * «مش» is colloquial as a word and part of «مشكلتين» and «مشتريات» as a substring; «بقى» is
 * colloquial and part of «تبقى». Matching substrings reported seven mixed-voice strings on the first
 * run and every one of them was a formal sentence containing a shorter colloquial word inside a
 * longer formal one - a detector that finds its own text inside other words is a detector nobody
 * will trust twice.
 */
const tokens = (value) => new Set(value.split(/[^\u0600-\u06FF]+/).filter(Boolean));
const hits = (value, markers) => {
  const words = tokens(value);
  return markers.filter((marker) =>
    marker.includes(' ') ? value.includes(marker) : words.has(marker),
  );
};

const mixed = [];
const twice = [];
const colloquial = [];
for (const [key, value] of strings) {
  const c = hits(value, COLLOQUIAL);
  const f = hits(value, FORMAL);
  if (c.length && f.length) mixed.push({ key, colloquial: c, formal: f });
  const retries = RETRY_IMPERATIVES.reduce((n, phrase) => n + value.split(phrase).length - 1, 0);
  if (retries > 1) twice.push({ key, count: retries });
  if (c.length && !f.length) colloquial.push({ key, markers: c, text: value });
}

const write = process.argv.includes('--write-ratchet');
if (write) {
  const record = Object.fromEntries(colloquial.map((c) => [c.key, c.text]));
  writeFileSync(
    RATCHET,
    `${JSON.stringify(
      {
        note: 'Colloquial strings recorded 2026-12-22, to be converted as their screens come under review. A key not in this file that is colloquial fails; a recorded key whose text changed fails, because the text is the fingerprint of what was accepted.',
        count: colloquial.length,
        strings: record,
      },
      null,
      2,
    )}\n`,
  );
  console.log(`recorded ${colloquial.length} colloquial string(s) in ${RATCHET}`);
  process.exit(0);
}

let recorded = {};
try {
  recorded = JSON.parse(readFileSync(RATCHET, 'utf8')).strings ?? {};
} catch {
  console.error(
    `✖ no ratchet at ${RATCHET} - run with --write-ratchet to record the current population`,
  );
  process.exit(2);
}

// REGISTER BELONGS TO A BLOCK, NOT TO A KEY. Rule 1 catches one string mixing the two voices; it cannot
// catch two strings in different registers inside one card, which is how «لا يوجد ختم بعد» and
// «مفيش ختم لسه» end up four lines apart. A namespace is the closest thing the dictionary has to a block:
// when most of a screen's strings are formal, the colloquial ones in it are the outliers and fail by name.
const namespaces = new Map();
for (const [key, value] of strings) {
  const ns = key.split('.')[0];
  const entry = namespaces.get(ns) ?? { formal: 0, colloquial: 0 };
  if (hits(value, COLLOQUIAL).length) entry.colloquial += 1;
  else if (hits(value, FORMAL).length) entry.formal += 1;
  namespaces.set(ns, entry);
}
const outliers = [];
for (const [key, value] of strings) {
  const ns = namespaces.get(key.split('.')[0]);
  const total = ns.formal + ns.colloquial;
  if (
    total >= 5 &&
    ns.formal / total >= 0.8 &&
    hits(value, COLLOQUIAL).length &&
    !hits(value, FORMAL).length
  ) {
    outliers.push({ key, markers: hits(value, COLLOQUIAL) });
  }
}

// NOT-YET-REVIEWED AND KEPT-ON-PURPOSE ARE TWO DIFFERENT FACTS, and a single count cannot tell them apart.
// A recorded string is `waiting` until its screen is reviewed and the string is converted; `kept` means the
// screen was reviewed and the colloquial wording was chosen, which needs a written reason because the
// product speaks formal in writing everywhere. Without that field the queue and a decision to keep look
// identical in six months, which is a ratchet wearing a new coat.
const recordOf = (key) => {
  const raw = recorded[key];
  return typeof raw === 'string' ? { text: raw, status: 'waiting' } : raw;
};
const recText = (key) => recordOf(key)?.text;
const added = colloquial.filter((c) => !(c.key in recorded));
const changed = colloquial.filter((c) => c.key in recorded && recText(c.key) !== c.text);
const paid = Object.keys(recorded).filter((key) => !colloquial.some((c) => c.key === key));
const badStatus = Object.keys(recorded).filter(
  (k) => !['waiting', 'kept'].includes(recordOf(k)?.status),
);
const keptNoReason = Object.keys(recorded).filter(
  (k) => recordOf(k)?.status === 'kept' && !String(recordOf(k)?.reason ?? '').trim(),
);
const waiting = Object.keys(recorded).filter((k) => recordOf(k)?.status === 'waiting');
const kept = Object.keys(recorded).filter((k) => recordOf(k)?.status === 'kept');

const failures = [];
if (mixed.length)
  failures.push(
    ...mixed.map(
      (m) =>
        `${m.key}: mixes the two voices - colloquial ${m.colloquial.join(', ')} beside formal ${m.formal.join(', ')}`,
    ),
  );
if (twice.length)
  failures.push(
    ...twice.map((t) => `${t.key}: gives the retry instruction ${t.count} times in one string`),
  );
if (outliers.length)
  failures.push(
    ...outliers.map(
      (o) =>
        `${o.key}: colloquial in a block that is otherwise formal (${o.markers.join(', ')}) - the block sets the register`,
    ),
  );
if (added.length)
  failures.push(
    ...added.map(
      (a) => `${a.key}: new colloquial string (${a.markers.join(', ')}) - write it in فصحى`,
    ),
  );
if (badStatus.length)
  failures.push(
    ...badStatus.map(
      (k) =>
        `${k}: recorded with status ${JSON.stringify(recordOf(k)?.status)} - use waiting or kept`,
    ),
  );
if (keptNoReason.length)
  failures.push(
    ...keptNoReason.map(
      (k) =>
        `${k}: kept colloquial with no reason written - the product speaks formal in writing, so keeping one needs a stated exception`,
    ),
  );
if (paid.length)
  failures.push(
    ...paid.map(
      (k) =>
        `${k}: no longer colloquial - delete its recorded entry, or the queue stops measuring what is left`,
    ),
  );
if (changed.length)
  failures.push(
    ...changed.map(
      (c) =>
        `${c.key}: colloquial text changed since it was recorded - the new text needs a decision`,
    ),
  );

if (failures.length) {
  console.error(`✖ copy register: ${failures.length} finding(s)\n  ${failures.join('\n  ')}`);
  process.exit(1);
}

// PER SCREEN, BECAUSE "NONE MIXING" WAS QUOTED AS IF IT MEANT "ALL MSA". Measured 30 Dec 2026: the
// summary said "none mixing voices" and was reported as "the copy register is clean", while the same
// run said "20 colloquial string(s) waiting for their screen's review". Both sentences were true and
// the second was the one that mattered: the register counts MIXING and COLLOQUIAL separately, and a
// sentence about mixing was used to imply a sentence about voice. So the queue is printed by the
// screen it belongs to, and the summary says which question it answered.
const byScreen = {};
for (const key of waiting) {
  const screen = key.split('.')[0];
  byScreen[screen] = (byScreen[screen] ?? 0) + 1;
}
const perScreen = Object.entries(byScreen)
  .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  .map(([screen, count]) => `${screen} ${count}`)
  .join(', ');

console.log(
  `✓ copy register: ${strings.size} Arabic strings, none mixing voices, none giving an instruction twice. ` +
    `${waiting.length} colloquial string(s) waiting for their screen's review, ${kept.length} kept with a written reason` +
    '.',
);
if (waiting.length) {
  console.log(
    `  colloquial strings still waiting, by screen: ${perScreen}. "None mixing voices" answers the ` +
      'MIXING question only: these are whole strings in Egyptian Arabic, and a screen counted here ' +
      'is not yet in one voice.',
  );
}
