#!/usr/bin/env node
/**
 * Two rules about a control, both from 2026-12-18, both the same shape: the right thing was optional.
 *
 * RULE 1 - A CONTROL'S BOUNDARY IS THE CONTROL TOKEN.
 * --border is a decorative separator at 1.23:1 against white, and it was carrying every input, select and
 * outlined button. WCAG 1.4.11 asks 3:1 for the boundary of a UI component, so the line that tells a
 * pharmacist where the field is failed the only standard that governs it. --border-control was added for
 * that job and adopted in six primitives by hand, which means a seventh control written tomorrow can
 * quietly use the decorative token and nothing says so. A second token nobody is required to use is a
 * token that gets used sometimes.
 *
 * RULE 2 - A STAT TAKES MONEY AS MONEY.
 * The cashier KPI grid printed six figures with no currency and no formatting while the header three lines
 * above it printed ج.م. Both money gates spare a prop position on purpose - a component that formats what
 * it is handed is right, and a check that reads a call site cannot see inside one - so `<Stat
 * value={summary.cash_total} />` was invisible to both. Stat now takes `money` plus `currency` as a pair
 * and refuses money without it at the type level; this rule is what stops the next call site being born
 * wrong. It reads the prop's name through the money gate's own `moneyName`, so the two cannot disagree
 * about what money is.
 *
 * USAGE
 *   node tools/design-rules/check-controls.mjs               the rules: exit 1 on any finding
 *   node tools/design-rules/check-controls.mjs --self-test   both directions, on synthetic source
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { MONEY_FORMATTER, moneyName } from './money.mjs';
import { stripCommentsKeepingLines } from './patterns.mjs';

const ROOT = resolve(fileURLToPath(new URL('../..', import.meta.url)));

/** The primitives that ARE a control: each must carry the control boundary token. */
const CONTROLS = [
  'packages/ui/src/input.tsx',
  'packages/ui/src/select.tsx',
  'packages/ui/src/date-input.tsx',
  'packages/ui/src/button.tsx',
  'packages/ui/src/search-field.tsx',
  'packages/ui/src/textarea.tsx',
];

// The token reaches a class string as the theme utility `border-border-control` (the theme maps
// --color-border-control), and the arbitrary-value form is accepted too so a primitive that cannot use
// the utility is not forced into a finding.
const CONTROL_TOKEN = /border-border-control\b|border-\[var\(--border-control\)\]/;
// `border-border` must not match the PREFIX of `border-border-control`, which is what a plain \b does
// because a hyphen is a word boundary: the first run of this rule called all four controls unbound
// because each of them carried the right token.
const DECORATIVE = /(?:^|[\s'"`])border-border(?!-control)\b|border-\[var\(--border\)\]/;

/** Every `<Stat ...>` element in a source, with its attribute text. */
function statElements(source) {
  const out = [];
  const open = /<Stat\b/g;
  let match = open.exec(source);
  while (match) {
    // Walk to the tag's closing '>', stepping over braces so `value={a > b}` does not end it early.
    let i = match.index + match[0].length;
    let depth = 0;
    for (; i < source.length; i += 1) {
      const c = source[i];
      if (c === '{') depth += 1;
      else if (c === '}') depth -= 1;
      else if (c === '>' && depth === 0) break;
    }
    out.push({ at: match.index, attrs: source.slice(match.index + match[0].length, i) });
    open.lastIndex = i;
    match = open.exec(source);
  }
  return out;
}

/** The expression inside `value={...}` of an attribute string, or null. */
function valueExpression(attrs) {
  const i = attrs.search(/\bvalue=\{/);
  if (i === -1) return null;
  let depth = 0;
  const start = i + 'value='.length;
  for (let k = start; k < attrs.length; k += 1) {
    if (attrs[k] === '{') depth += 1;
    else if (attrs[k] === '}') {
      depth -= 1;
      if (depth === 0) return attrs.slice(start + 1, k).trim();
    }
  }
  return null;
}

/**
 * Rule 2 on one attribute string: a money value passed as `value` instead of `money`.
 *
 * A VALUE THAT ALREADY WENT THROUGH THE FORMATTER IS NOT THIS RULE'S SUBJECT. money.mjs defines what a
 * money render is for both money gates, and its own comment says `formatMoney(row.total, currency)` "is
 * the answer, not the defect, and so is a ternary whose branches both go through it". This rule read
 * `moneyName` from there and not `MONEY_FORMATTER`, so the two definitions disagreed in exactly that
 * shape: a `value` that hands the amount to the shared formatter behind a null check was reported as
 * money printed raw, and the only way to clear it was to move the same expression behind a helper or
 * into `money=` - which is editing the code to please the gate. Measured 23 Dec 2026 on
 * staff/[id]/page.tsx, the tree's only finding: `value={drawers.total_difference === null ? '—' :
 * formatMoney(...)}`.
 *
 * What still fails is unchanged: a money value reaching `value` unformatted, in any shape.
 */
function statMoneyDefect(attrs) {
  if (/\bmoney=/.test(attrs)) return null;
  const expr = valueExpression(attrs);
  if (!expr) return null;
  if (MONEY_FORMATTER.test(expr)) return null;
  // A template holding one expression is the same value with string glue around it:
  // `${summary.cash_total} (${summary.cash_count})` prints money, so the money half has to be
  // formatted. The parenthesised count is not money and does not make the total not money.
  const inner = expr.replace(/^`|`$/g, '');
  const first =
    inner
      .split('(')[0]
      ?.replace(/\$\{|\}/g, '')
      .trim() ?? '';
  return moneyName(first) ? first : null;
}

if (process.argv.includes('--self-test')) {
  // RULE 1, both directions.
  const controlOk = `'border border-border-control px-3'`;
  const controlBad = `'border border-border px-3'`;
  const r1 = [
    [controlOk, false],
    [controlBad, true],
    [`'border-transparent bg-primary-600'`, false],
  ].map(([line, shouldFlag]) => ({ line, shouldFlag, flagged: DECORATIVE.test(line) }));
  const r1ok = r1.every((x) => x.flagged === x.shouldFlag);
  // RULE 2, both directions. The real lines from the cashier page before and after the fix.
  const r2 = [
    ['label={t("x")} value={summary.cash_total}', true],
    ['label={t("x")} value={z.total_sales} highlight', true],
    ['label={t("x")} value={`${summary.cash_total} (${summary.cash_count})`}', true],
    ['label={t("x")} money={summary.cash_total} currency={currency}', false],
    ['label={t("x")} value={String(z.invoice_count)}', false],
    [
      'label={t("x")} value={`${formatMoney(summary.cash_total, currency)} (${summary.cash_count})`}',
      false,
    ],
    // A conditional whose money branch is the shared formatter: formatted, and spared.
    [`label={t('x')} value={row.total === null ? '—' : formatMoney(row.total, 'EGP')}`, false],
    // The same conditional with the formatter taken out: the defect, unchanged.
    [`label={t('x')} value={row.total === null ? '—' : row.total}`, true],
  ].map(([attrs, shouldFlag]) => ({ attrs, shouldFlag, flagged: statMoneyDefect(attrs) !== null }));
  const r2ok = r2.every((x) => x.flagged === x.shouldFlag);
  for (const x of r1)
    console.log(
      `  ${x.flagged === x.shouldFlag ? 'ok  ' : 'FAIL'} rule1 ${x.flagged ? 'flags' : 'spares'} ${x.line}`,
    );
  for (const x of r2)
    console.log(
      `  ${x.flagged === x.shouldFlag ? 'ok  ' : 'FAIL'} rule2 ${x.flagged ? 'flags' : 'spares'} ${x.attrs}`,
    );
  const ok = r1ok && r2ok;
  console.log(
    ok ? 'self-test: both rules fire and spare, in both directions' : 'self-test: FAILED',
  );
  process.exit(ok ? 0 : 1);
}

const findings = [];

// RULE 1
for (const rel of CONTROLS) {
  let source;
  try {
    source = stripCommentsKeepingLines(readFileSync(join(ROOT, rel), 'utf8'));
  } catch {
    continue; // a primitive that does not exist yet is not a finding
  }
  if (!/\bborder\b/.test(source)) continue;
  if (!CONTROL_TOKEN.test(source)) {
    findings.push(
      `${rel}: a control with no control boundary - its resting border does not use ${CONTROL_TOKEN}`,
    );
  }
  const lines = source.split('\n');
  lines.forEach((line, i) => {
    if (DECORATIVE.test(line) && !line.includes('border-control')) {
      findings.push(
        `${rel}:${i + 1}: a control's resting border resolves to the decorative token (${line.trim().slice(0, 90)})`,
      );
    }
  });
}

// RULE 2
const walk = (dir) => {
  const out = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      if (entry === 'node_modules' || entry.startsWith('.')) continue;
      out.push(...walk(full));
    } else if (/\.tsx?$/.test(entry) && !entry.includes('.test.')) out.push(full);
  }
  return out;
};
const SCANNED = [...walk(join(ROOT, 'apps/web/src')), ...walk(join(ROOT, 'packages/ui/src'))];
if (SCANNED.length === 0) {
  console.log(
    'FAIL: the walk found no source under either root - a glob that stopped matching is not a clean tree',
  );
  process.exit(1);
}
for (const file of SCANNED) {
  const source = stripCommentsKeepingLines(readFileSync(file, 'utf8'));
  if (!source.includes('<Stat')) continue;
  const rel = relative(ROOT, file);
  for (const el of statElements(source)) {
    const expr = statMoneyDefect(el.attrs);
    if (!expr) continue;
    const line = source.slice(0, el.at).split('\n').length;
    findings.push(
      `${rel}:${line}: <Stat value={${expr}}> prints money without the formatter - pass money={${expr}} currency={...}`,
    );
  }
}

if (findings.length > 0) {
  console.log('control rules:');
  for (const f of findings) console.log(`  ${f}`);
  console.log(
    `\n${SCANNED.length} file(s) scanned, ${findings.length} finding(s). A control boundary is the control token; money is money.`,
  );
  process.exit(1);
}
console.log(
  `controls: ${SCANNED.length} file(s) scanned, every control carries the control boundary token, and no Stat prints money as a value`,
);
