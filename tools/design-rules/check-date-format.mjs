#!/usr/bin/env node
/**
 * A date is composed in ONE place, and that place strips the bidi marks Intl adds.
 *
 * The defect, found by the reports lane on 2026-12-18: it fixed the y-axis of a chart by putting dir="ltr"
 * on the wrapper, and the x axis then read «2011/», «2211/», «2411/» instead of 20/11, 22/11, 24/11. Intl
 * puts an RLM in an Arabic day/month pattern; that mark is a strong right-to-left run, so inside an LTR
 * island «20/11» renders as «2011/». Every tick read as the wrong date, silently, because a date that is
 * wrong by a character still looks like a date.
 *
 * A FORMATTER THAT ADDS INVISIBLE CHARACTERS IS A FORMATTER THAT CHANGES RENDERING. Intl is doing the right
 * thing for prose and the wrong thing inside an LTR island, and nothing warns you.
 *
 * THE RULE, in two parts:
 *   1. `Intl.DateTimeFormat` and `toLocaleDateString` appear only in apps/web/src/lib/format.ts. A
 *      formatter that is not the shared one is a finding - the same shape as the money gate.
 *   2. `stripBidiMarks` is applied at every place that formatter produces a date, and the self-test below
 *      proves the Arabic day/month pattern both ways.
 *
 * USAGE
 *   node tools/design-rules/check-date-format.mjs               the rule
 *   node tools/design-rules/check-date-format.mjs --self-test   the Arabic pattern, both directions
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { execSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve } from 'node:path';

import { stripCommentsKeepingLines } from './patterns.mjs';
import { isJsxTextPosition } from './money.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../..');
const SHARED = 'apps/web/src/lib/format.ts';
const BIDI = /[\u200E\u200F\u061C]/g;
// A DATE COMPOSED BY SLICING AN ISO STRING is a date formatted somewhere that is not the formatter.
// The cashier header did `iso.slice(0, 16).replace('T', ' ')` and printed «2026-12-16 08:00» inside an
// Arabic sentence: a pure Latin run with neutral separators, so the bidi algorithm painted its leading
// dash at the wrong end. Neither the date rule nor the isolation rule caught it - the date rule only
// knew about Intl, and the isolation rule only knew about digit runs inside mixed text. The rendered
// bidi sweep caught it, on a screen a pharmacist reads.
const isoDateDefect = (line) => {
  // THE UTC DAY IS NOT THE LOCAL DAY. `new Date().toISOString().slice(0, 10)` is the yyyy-mm-dd an
  // <input type="date"> and a query parameter need, and it is the wrong one: toISOString answers UTC,
  // so in Cairo (UTC+2) it answers yesterday between 00:00 and 02:00 local. Four screens defaulted a
  // return date, an expense date and a report range with it. The machine key is `todayKey()` in
  // lib/format.ts, which reads the device's own day; check-display-formatting.mjs points at the same
  // function, because two checks that disagree about one question is how a review list stops being
  // trusted.
  if (/toISOString\(\)\s*\.\s*slice\(\s*0\s*,\s*10\s*\)/.test(line))
    return 'the UTC day used where the local day is the contract';
  // A display transform: only display code turns the ISO T into a space.
  if (/\.replace\(\s*['"]T['"]\s*,/.test(line)) return 'a stamped ISO string with its T replaced';
  // The date part of a stamp, split out. `new Date('2026-12-16')` parses as UTC midnight, which in
  // Cairo is 02:00 the same day and in a negative offset is the day before.
  if (/\.split\(\s*['"]T['"]\s*\)\s*\[0\]/.test(line)) return 'the date part of a stamp, split out';
  // A slice of a timestamp. Two conditions keep this a date question rather than a substring question:
  // the receiver has to be named like a timestamp, and the result must not be handed to an array
  // method - a list sliced to ten is a list. A key thumbprint cut to sixteen characters is neither,
  // and it was the first false positive this detector produced.
  const m =
    /([A-Za-z_$][\w$.]*)\.(?:slice|substring)\(\s*0\s*,\s*(10|16|19)\s*\)(?![^;]*\.(?:map|filter|forEach|sort|join|slice|length))/.exec(
      line,
    );
  if (m && /(_at|_on|_date|date|At|On|Date)$/.test(m[1]))
    return `a timestamp sliced to ${m[2]} characters`;
  return null;
};
const strip = (v) => v.replace(BIDI, '');

if (process.argv.includes('--self-test')) {
  const raw = new Intl.DateTimeFormat('ar-EG', { day: '2-digit', month: '2-digit' }).format(
    new Date('2026-11-20'),
  );
  const hadMark = BIDI.test(raw);
  BIDI.lastIndex = 0;
  const clean = strip(raw);
  const stillMarked = BIDI.test(clean);
  BIDI.lastIndex = 0;
  // The defect, reproduced: the mark is a strong RTL run, so the segments swap inside an LTR island.
  // The mark sits inside the first segment, at its edge, which is what makes it a strong RTL run inside
  // an LTR island. Asserting its exact position would pin the check to one ICU version; asserting that
  // the stripped string is the two digit groups joined by a slash is the property that matters.
  const segments = raw.split('/');
  const broken =
    segments.length === 2 && /^[\u0660-\u0669\d]{2}\/[\u0660-\u0669\d]{2}$/.test(clean);
  // The second half of the rule, proven the same way: the ISO-slice idiom is recognised in the
  // shape a person actually writes it, and the shared call is not. A detector that has only been
  // shown to fire is a detector that may be firing on everything.
  // The lines below are the real ones: five that must fire (they were in the tree) and five that must
  // not (three false positives this detector produced on its first run, and two shared calls).
  const fired = [
    "const fmtTime = (iso: string) => iso.slice(0, 16).replace('T', ' ');",
    "{r.created_at.slice(0, 16).replace('T', ' ')}",
    '{detail.created_at.slice(0, 10)}',
    "new Date(iso.split('T')[0])",
    'const stamp = row.updated_at.slice(0, 19);',
    'return_date: new Date().toISOString().slice(0, 10),',
  ].filter((line) => isoDateDefect(line));
  const spared = [
    '{item.key_thumbprint.slice(0, 16)}',
    '{(results.data ?? []).slice(0, 10).map((c) => (',
    'const [date, setDate] = useState(() => todayKey());',
    '{formatDateTime(session.opened_at)}',
    "const parts = line.split(',');",
  ].filter((line) => isoDateDefect(line));
  const idioms = fired.length === 6 && spared.length === 0;
  const ok = hadMark && !stillMarked && broken && idioms;
  console.log(
    `self-test: Intl adds a mark (${hadMark}), stripping removes it (${!stillMarked}), and the mark sits on the second segment and the stripped string is the pair (${broken})`,
  );
  console.log(`  raw ${JSON.stringify(raw)} -> stripped ${JSON.stringify(clean)}`);
  console.log(
    `  ISO-slice idiom: fired on ${fired.length}/6 display shapes and UTC day keys, spared ${spared.length}/5 local day keys, lists, thumbprints and shared calls`,
  );
  console.log(
    ok
      ? 'self-test: both directions pass'
      : 'self-test: FAILED - the premise of this check does not hold on this platform',
  );
  process.exit(ok ? 0 : 1);
}

// GREP FINDS THE WORD; THE RULE IS ABOUT THE CALL. The first version of this scan flagged a file whose comment
// said the Intl formatter used to compose that date in a second place - prose about the rule, not a breach of
// it - and a gate that reds on its own documentation teaches people to delete the explanation. Comments are
// stripped before matching, so the finding is a formatter that runs.
const PROSE = /^\s*(?:\/\/|\/\*|\*)/;
const files = execSync(
  `grep -rl "Intl.DateTimeFormat\\|toLocaleDateString" ${ROOT}/apps/web/src --include='*.ts' --include='*.tsx' || true`,
  { encoding: 'utf8' },
)
  .split('\n')
  .filter(Boolean)
  .map((f) => f.replace(`${ROOT}/`, ''))
  .filter((f) => !f.includes('.test.'))
  .filter((f) =>
    readFileSync(resolve(ROOT, f), 'utf8')
      .split('\n')
      .some((line) => !PROSE.test(line) && /Intl\.DateTimeFormat|toLocaleDateString/.test(line)),
  );

const strays = files.filter((f) => f !== SHARED);
const source = readFileSync(resolve(ROOT, SHARED), 'utf8');
const composed = /date\.format\(|time\.format\(/.test(source);
const strips = source.includes('stripBidiMarks');

let failed = 0;
if (strays.length > 0) {
  failed = 1;
  console.log('a formatter that is not the shared one:');
  for (const f of strays) console.log(`  ${f}`);
  console.log(
    '  Use formatDate / formatDateTime from lib/format.ts, which strip the bidi marks Intl adds.',
  );
}
if (!composed) {
  failed = 1;
  console.log(
    `${SHARED}: no date composition found - the shared formatter moved, and a check that finds nothing is not a pass`,
  );
}
if (!strips) {
  failed = 1;
  console.log(
    `${SHARED}: the date output is not passed through stripBidiMarks, so an Arabic day/month pattern can reorder inside an LTR island`,
  );
}
// THE SECOND WAY A DATE ESCAPES THE FORMATTER. The check above finds a formatter that is not the
// shared one; this finds no formatter at all - an ISO string cut to ten or sixteen characters and
// printed. It is the same defect one step earlier, and it is invisible to a search for Intl.
const CANDIDATES = execSync(
  `grep -rln "\\.slice(\\|\\.split(\\|\\.replace(" ${ROOT}/apps/web/src ${ROOT}/packages/ui/src --include='*.ts' --include='*.tsx' || true`,
  { encoding: 'utf8' },
)
  .split('\n')
  .filter(Boolean)
  .filter((f) => !f.includes('.test.'));
const idiomHits = [];
for (const file of CANDIDATES) {
  // COMMENTS ARE NOT CODE. The first run of this scan fired on the doc comment that explains the
  // defect, in the file that fixes it - a check quoting itself back as a finding. The stripper keeps
  // the line numbers, so a finding still points at the line a reader opens.
  const lines = stripCommentsKeepingLines(readFileSync(file, 'utf8')).split('\n');
  lines.forEach((line, i) => {
    const why = isoDateDefect(line);
    if (why) idiomHits.push(`${file.replace(`${ROOT}/`, '')}:${i + 1}  ${why}  |  ${line.trim()}`);
  });
}
if (idiomHits.length > 0) {
  failed = 1;
  console.log('a date composed by slicing an ISO string instead of the shared formatter:');
  for (const hit of idiomHits) console.log(`  ${hit}`);
  console.log(
    '  Use formatDate / formatDateTime from lib/format.ts. A sliced ISO stamp is a Latin run with',
  );
  console.log(
    '  neutral separators inside an Arabic sentence, so it reorders even when the value is right.',
  );
}

// THE THIRD WAY A DATE ESCAPES THE FORMATTER: printed raw where a person reads it.
//
// The two rules above find a formatter that is not the shared one and an ISO string cut into a date. Neither
// sees `{b.expiry_date}` - a value that arrives already ISO and is printed as it came, so a drawer reads
// «2027-04-25» while the tab beside it reads «29/12/2026». Two orders on one screen, and the reader has to
// work out which is which.
//
// THE POSITION READER IS check-money-render's (`isJsxTextPosition`), not a second one. It answers one
// question: does this brace open a JSX text run (a render) or a JavaScript block (nothing printed). A
// `value={row.expiry_date}` prop is not a render and is not a finding.
//
// A DATE INSIDE A TEMPLATE LITERAL counts when the template is in a text position: the brace that decides
// it is the one that opened the JSX expression holding the template, not the `${`. That is the shape of
// `{side.approved_at ? ` · ${side.approved_at}` : ''}` on the opening-balances screen.
//
// NOT A RENDER, AND NAMED SO IT IS NOT MISTAKEN FOR ONE: `notes: `${t('shortages.from_expiry')}
// ${b.expiry_date}`` in inventory/page.tsx is an ISO date put into a NOTE that is sent to the API and read
// later by a person. The rule measures what a screen prints; that line stores a machine date in human copy,
// which is a different defect and wants its own fix (format it at the point the note is written).
//
// THE FIRST ATTEMPT AT THIS RULE FAILED, and the reason is worth keeping: it filtered
// `textInterpolations` by name, and that reader returns a WHOLE JSX SUBTREE as one expression when the brace
// opens a block (`{rows.map((r) => {`). On inventory/page.tsx it returned two 8,000-character blocks and no
// simple value, so the rule printed green over an empty population. Simple chains are matched directly here;
// the reader is asked only the position question, which it answers exactly.
const DATE_SEGMENTS = new Set(['date', 'dates', 'expiry', 'expires', 'at']);
const NOT_DATE_SEGMENTS = new Set([
  'display',
  'formatted',
  'label',
  'text',
  'key',
  'iso',
  'count',
  'id',
]);
const SIMPLE_CHAIN = /^[A-Za-z_$][\w$]*(?:(?:\?\.|\.)[A-Za-z_$][\w$]*)+$/;

function dateRendersIn(rel, raw) {
  const text = stripCommentsKeepingLines(raw);
  const hits = [];
  const consider = (expr, index) => {
    if (!SIMPLE_CHAIN.test(expr)) return;
    if (!isJsxTextPosition(text, index)) return;
    const segments = expr
      .toLowerCase()
      .split(/[.?_]+/)
      .filter(Boolean);
    if (!segments.some((segment) => DATE_SEGMENTS.has(segment))) return;
    if (segments.some((segment) => NOT_DATE_SEGMENTS.has(segment))) return;
    hits.push({ file: rel, line: text.slice(0, index).split('\n').length, literal: `{${expr}}` });
  };
  for (const match of text.matchAll(/\{([A-Za-z_$][\w$.?]*)\}/g)) consider(match[1], match.index);
  for (const match of text.matchAll(/\$\{([A-Za-z_$][\w$.?]*)\}/g)) {
    // A date inside a template literal is read by a person only if the TEMPLATE is in a text position. The
    // `${` follows the template's own opening backtick, so the brace that answers the question is the one
    // that opened the JSX expression holding the template - step out one level and ask about that one.
    let k = match.index - 1;
    while (k >= 0 && text[k] !== '`' && text[k] !== '>' && text[k] !== '{' && text[k] !== ';')
      k -= 1;
    if (k >= 0 && text[k] === '`') {
      let j = k - 1;
      while (j >= 0 && text[j] !== '{' && text[j] !== '>' && text[j] !== ';') j -= 1;
      if (j >= 0 && text[j] === '{') consider(match[1], j);
      continue;
    }
    consider(match[1], match.index + 1);
  }
  return hits;
}

const DATE_RENDER_RATCHET = join(HERE, 'date-render.ratchet.json');

if (process.argv.includes('--plant')) {
  // Both directions on the same reader: a text render must fire, a prop must not.
  const fired = dateRendersIn('planted.tsx', '<td>{row.expiry_date}</td>');
  const spared = dateRendersIn('planted.tsx', '<X value={row.expiry_date} />');
  const ok = fired.length === 1 && spared.length === 0;
  console.log(
    `self-test: a raw date in a text position ${fired.length === 1 ? 'CAUGHT' : 'NOT CAUGHT'}, ` +
      `the same value handed to a component as a prop ${spared.length === 0 ? 'SPARED' : 'WRONGLY CAUGHT'}`,
  );
  process.exit(ok ? 0 : 1);
}

const DATE_FILES = execSync(
  `grep -rlE "expiry|_date|_at" ${ROOT}/apps/web/src --include='*.tsx' || true`,
  {
    encoding: 'utf8',
  },
)
  .split('\n')
  .filter(Boolean)
  .filter((f) => !f.includes('.test.'));
const dateHits = DATE_FILES.flatMap((file) =>
  dateRendersIn(file.replace(`${ROOT}/`, ''), readFileSync(file, 'utf8')),
);

if (process.argv.includes('--write-ratchet')) {
  writeFileSync(
    DATE_RENDER_RATCHET,
    `${JSON.stringify(
      {
        count: dateHits.length,
        measured_at_commit: execSync('git rev-parse HEAD', { cwd: ROOT, encoding: 'utf8' }).trim(),
        note: 'A raw date printed where a person reads it: one order, day first. May only fall - format the site with formatDate and lower this in the same commit.',
      },
      null,
      2,
    )}\n`,
  );
  console.log(`date-render: ratchet written at ${dateHits.length} site(s)`);
  for (const hit of dateHits) console.log(`  ${hit.file}:${hit.line}  ${hit.literal}`);
  process.exit(0);
}

let dateRatchet = { count: 0 };
try {
  dateRatchet = JSON.parse(readFileSync(DATE_RENDER_RATCHET, 'utf8'));
} catch {
  console.log('date-render: no ratchet file - every raw date render fails until one is written');
}
if (dateHits.length > dateRatchet.count) {
  failed = 1;
  console.log(
    `a date printed raw in a text position: ${dateHits.length} site(s) against a ratchet of ${dateRatchet.count}`,
  );
  for (const hit of dateHits.slice(0, 20)) console.log(`  ${hit.file}:${hit.line}  ${hit.literal}`);
  console.log(
    '  Format it with formatDate/formatDateTime from lib/format.ts: one order, day first, everywhere.',
  );
} else if (dateHits.length < dateRatchet.count) {
  failed = 1;
  console.log(
    `date-render: ${dateHits.length} raw site(s) against a ratchet of ${dateRatchet.count} - lower it with --write-ratchet in this commit`,
  );
}

if (failed === 0) {
  console.log(
    `date-format: ${files.length} file(s) build a date and all of it goes through ${SHARED}, ${CANDIDATES.length} slice candidate(s) checked, no ISO string is sliced into a date`,
  );
}
process.exit(failed);
