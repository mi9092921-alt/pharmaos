#!/usr/bin/env node
/**
 * A UNIT NOUN IS NEVER WRITTEN IN A TEMPLATE.
 *
 * The defect this guards, from the 19 Dec census: the POS printed a numeral next to
 * the unit name the API sent - «المطلوب 2 علبة» - at two, three and eleven alike,
 * because the noun arrived as a `{unit}` token and a token cannot agree with a
 * number. `lib/arabic-count.ts` now owns a table keyed by that name, and the noun
 * arrives inside the phrase: «المطلوب علبتان».
 *
 * A fix that can come back is a fix with no check. The shape that comes back is one
 * of two:
 *   1. a template that interpolates a unit name again - `{unit}` or `{smallestUnit}` -
 *      because it reads like the simplest way to print the sentence; or
 *   2. a template that writes the noun itself beside a numeral placeholder, which is
 *      the same defect spelled without a token.
 *
 * WHAT THIS DOES NOT DO: it cannot see a call site that passes a raw number into a
 * template whose noun the template still writes. That is what the sentence tests in
 * apps/web/src/lib/arabic-count-sites.test.ts hold, one sentence at a time. This
 * check is the durable half: the shape, not the call.
 *
 * USAGE
 *   node tools/design-rules/check-arabic-units.mjs              the rule
 *   node tools/design-rules/check-arabic-units.mjs --self-test   proves it fails
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { stripCommentsKeepingLines } from './patterns.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const I18N = resolve(ROOT, 'apps/web/src/lib/i18n.ts');

/** The unit names the POS sends today, plus the placeholder names that carried one
 *  before the table existed. A name added to UNIT_NOUNS belongs here too - the
 *  finding is "a noun next to a numeral", and it does not care which noun. */
const UNIT_NOUNS = ['علبة', 'شريط', 'قرص', 'أنبوبة', 'زجاجة', 'كيس', 'أمبول'];
const UNIT_TOKENS = ['unit', 'smallestUnit'];

/** Keys where a unit name is a LABEL in an equation rather than a counted noun:
 *  «1 علبة = 10 أقراص» prints the factor between two unit names, and neither name is
 *  counted by a numeral. It is not in the census - the key does not exist on the queue
 *  tree - but it does on the page branches, so it is named here rather than left to
 *  match the rule by accident. */
const UNIT_TOKEN_EXEMPT = new Set(['pos.unit_factor']);

/**
 * THE DICTIONARY IS NOT THE ONLY PLACE A NOUN IS WRITTEN BY HAND.
 *
 * The two shapes above live in i18n.ts. The same defect is a JSX text node or a template literal at a
 * call site - `{days} يوم`, `\`${hours} ساعة\`` - and a dictionary-only check cannot see it. So the same
 * question is asked of the source, against a noun list widened past the units: a duration, a difference,
 * an invoice and a customer all take the 3-10 plural, and «5 فرقًا» shipped because «فرق» was never in a
 * list that only held units. A check with a closed population reports green about everything outside it.
 *
 * WHAT IS NOT A FINDING: the word after the interpolation must be one of the declared nouns. A rule that
 * fired on any Arabic word would flag «{i + 1} متوفر» and every `{name} في` in the app, and a rule that
 * cries wolf is switched off. Comments are stripped with the shared reader for the same reason: a rule
 * that matches prose is a rule that lies, and both of the first two "findings" this scan produced were
 * comments explaining the fix.
 */
const COUNTED_NOUNS = [
  ...UNIT_NOUNS,
  'يوم',
  'أيام',
  'ساعة',
  'ساعات',
  'فرق',
  'فروق',
  'فاتورة',
  'فواتير',
  'عميل',
  'عملاء',
  'إيصال',
  'إيصالات',
  'شهر',
  'أشهر',
  'أسبوع',
  'أسابيع',
  'صنف',
  'أصناف',
  'عنصر',
  'عناصر',
  'وحدة',
  'وحدات',
  'عبوة',
  'عبوات',
  'قطعة',
  'قطع',
];

/** `{expr} noun` and `${expr} noun`, where the noun is one this product counts. */
export function findSourceCountedNounDefects(files) {
  const findings = [];
  for (const { file, text } of files) {
    const code = stripCommentsKeepingLines(text);
    for (const pattern of [
      /(?<!\$)\{\s*([^{}\n]{1,60}?)\s*\}\s*([\u0600-\u06ff]{2,})/g,
      /\$\{\s*([^{}\n]{1,60}?)\s*\}\s*([\u0600-\u06ff]{2,})/g,
    ]) {
      for (const match of code.matchAll(pattern)) {
        const expr = match[1].trim();
        const word = match[2];
        if (!COUNTED_NOUNS.includes(word)) continue;
        // The phrase already came from the table: counted(...) returns the number AND its noun.
        if (/\bcounted[A-Za-z]*\s*\(/.test(expr)) continue;
        findings.push({
          file,
          why: `writes «${word}» after an interpolation: the counted phrase has to come from lib/arabic-count.ts`,
          text: match[0].replace(/\s+/g, ' '),
        });
      }
    }
  }
  return findings;
}

/** Every source file the rule reads, with comments stripped by the caller. */
function sourceFiles() {
  const SRC = resolve(ROOT, 'apps/web/src');
  const out = [];
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      const full = join(dir, name);
      if (statSync(full).isDirectory()) walk(full);
      else if (/\.(tsx?|mjs)$/.test(name) && !/\.test\./.test(name)) {
        const rel = relative(SRC, full).split('\\').join('/');
        if (rel === 'lib/i18n.ts' || rel === 'lib/i18n-dynamic-keys.ts') continue;
        out.push({ file: `apps/web/src/${rel}`, text: readFileSync(full, 'utf8') });
      }
    }
  };
  walk(SRC);
  return out;
}

/** Declared exemptions, keyed `file::text`, each with the reason it is not the defect. */
function exemptions() {
  const path = resolve(HERE, 'arabic-units.exempt.json');
  try {
    return JSON.parse(readFileSync(path, 'utf8')).exempt ?? {};
  } catch {
    return {};
  }
}

/**
 * Every key of one dictionary, as the source writes it. The same reader check-i18n
 * uses, for the same reason: a dictionary ends at its 2-space close, and a
 * continuation line of a wrapped value is indented deeper than a key.
 */
export function dictionaryEntries(source, name) {
  const start = source.indexOf(`  ${name}: {`);
  if (start < 0) return new Map();
  const lines = source.slice(start).split('\n');
  const entries = new Map();
  let key = null;
  let parts = [];
  const flush = () => {
    if (key !== null) entries.set(key, parts.join(' '));
    key = null;
    parts = [];
  };
  for (const line of lines.slice(1)) {
    if (/^ {2}\},?\s*$/.test(line) || /^ {2}\w+: \{/.test(line)) {
      flush();
      break;
    }
    if (/^\s*\/\//.test(line)) continue;
    const entry = line.match(/^ {4}'([^']+)':(.*)$/);
    if (entry) {
      flush();
      key = entry[1];
      parts = [entry[2]];
    } else if (key !== null) {
      parts.push(line.trim());
    }
  }
  return entries;
}

/** Every finding in a pair of dictionaries: `{ key, locale, why, text }`. */
export function findArabicUnitDefects(ar, en) {
  const findings = [];
  for (const [locale, entries] of [
    ['ar', ar],
    ['en', en],
  ]) {
    for (const [key, value] of entries) {
      if (UNIT_TOKEN_EXEMPT.has(key)) continue;
      for (const token of UNIT_TOKENS) {
        if (value.includes(`{${token}}`)) {
          findings.push({
            key,
            locale,
            why: `interpolates {${token}}: a unit name must arrive as a counted phrase (countedUnit), not as a token`,
            text: value,
          });
        }
      }
      if (locale !== 'ar') continue;
      // A numeral placeholder touching a unit noun, either side of it.
      for (const noun of UNIT_NOUNS) {
        const before = new RegExp(`\\{\\w+\\}\\s*${noun}`);
        const after = new RegExp(`${noun}\\s*\\{\\w+\\}`);
        if (before.test(value) || after.test(value)) {
          findings.push({
            key,
            locale,
            why: `writes «${noun}» beside a numeral placeholder: the noun has to come from the table`,
            text: value,
          });
        }
      }
    }
  }
  return findings;
}

const PLANTED = [
  {
    why: 'a unit token came back',
    ar: new Map([['pos.example', 'المطلوب {asked} {unit}']]),
    en: new Map([['pos.example', 'Asked {asked} {unit}']]),
  },
  {
    why: 'the noun was written into the sentence',
    ar: new Map([['pos.example', 'المطلوب {count} علبة']]),
    en: new Map(),
  },
  {
    why: 'the noun was written before the placeholder',
    ar: new Map([['pos.example', 'العلبة {count} في الرف']]),
    en: new Map(),
  },
];

function selfTest() {
  let failed = 0;
  for (const plant of PLANTED) {
    const found = findArabicUnitDefects(plant.ar, plant.en);
    if (found.length === 0) {
      console.error(`SELF-TEST FAILED: ${plant.why} was not caught`);
      failed += 1;
    } else {
      console.log(`self-test ok: ${plant.why} -> ${found[0].key}: ${found[0].why}`);
    }
  }
  // THE SOURCE SCAN, both directions and the two shapes that must NOT fire. A rule that has only ever
  // said "clean" cannot be told from one that is broken, and a rule that fires on prose or on an
  // adjective is a rule people switch off.
  const SOURCE_CASES = [
    { why: 'a JSX text node writes the noun', text: '<p>{days} يوم</p>', expect: 1 },
    { why: 'a template literal writes the noun', text: 'const s = `${hours} ساعة`;', expect: 1 },
    { why: 'a comment is not code', text: '// {days} يوم\n<p>{days}</p>', expect: 0 },
    {
      why: 'an adjective after a number is not a counted noun',
      text: '<p>{i + 1} متوفر</p>',
      expect: 0,
    },
    { why: 'a counted phrase from the table passes', text: '<p>{counted(n, DAYS)}</p>', expect: 0 },
  ];
  for (const sourceCase of SOURCE_CASES) {
    const found = findSourceCountedNounDefects([{ file: 'planted.tsx', text: sourceCase.text }]);
    if (found.length === sourceCase.expect) {
      console.log(`self-test ok: ${sourceCase.why} -> ${found.length} finding(s)`);
    } else {
      console.error(
        `SELF-TEST FAILED: ${sourceCase.why} -> ${found.length} finding(s), expected ${sourceCase.expect}`,
      );
      failed += 1;
    }
  }

  // The negative case: a sentence that carries the noun in the phrase must pass.
  const clean = findArabicUnitDefects(
    new Map([['pos.example', 'المطلوب {asked}، المتاح الصالح {available}']]),
    new Map([['pos.example', 'Asked {asked}, {available} in valid stock']]),
  );
  if (clean.length > 0) {
    console.error(`SELF-TEST FAILED: a correct sentence was flagged: ${clean[0].why}`);
    failed += 1;
  } else {
    console.log('self-test ok: a counted phrase with no unit token passes');
  }
  return failed === 0;
}

function main() {
  if (process.argv.includes('--self-test')) {
    process.exit(selfTest() ? 0 : 1);
  }
  const source = readFileSync(I18N, 'utf8');
  const findings = findArabicUnitDefects(
    dictionaryEntries(source, 'ar'),
    dictionaryEntries(source, 'en'),
  ).map((f) => ({
    where: `${I18N.replace(`${ROOT}/`, '')} [${f.locale}] ${f.key}`,
    why: f.why,
    text: f.text,
  }));

  const exempt = exemptions();
  const scanned = sourceFiles().length;
  const sourceFindings = findSourceCountedNounDefects(sourceFiles())
    .filter((f) => !(`${f.file}::${f.text}` in exempt))
    .map((f) => ({ where: f.file, why: f.why, text: f.text }));

  const all = [...findings, ...sourceFindings];
  if (all.length > 0) {
    for (const f of all) {
      console.error(`${f.where}: ${f.why}\n    ${f.text}`);
    }
    console.error(
      `\n${all.length} counted-noun finding(s) (${findings.length} in the dictionary, ${sourceFindings.length} in source). ` +
        'The table is lib/arabic-count.ts (UNIT_NOUNS, countedUnit). A false positive goes in ' +
        'tools/design-rules/arabic-units.exempt.json with the reason, keyed file::text.',
    );
    process.exit(1);
  }
  console.log(
    `arabic units OK — no template interpolates a unit name, no numeral placeholder sits beside a unit noun, ` +
      `and ${scanned} source file(s) write no counted noun after an interpolation ` +
      `(${Object.keys(exempt).length} declared exemption(s))`,
  );
}

main();
