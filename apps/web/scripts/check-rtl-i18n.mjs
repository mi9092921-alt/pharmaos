/**
 * Automated RTL & Localization Guard (check:rtl / part of check:i18n).
 *
 * Prevents regressions in:
 *   1. Physical directional Tailwind classes (ml-/mr-/pl-/pr-/left-/right-/
 *      text-left/text-right/rounded-l/rounded-r/border-l/border-r/space-x-)
 *      — enforces logical start/end spacing & alignment (ms-/me-/ps-/pe-/
 *      start-/end-/text-start/text-end/gap-*).
 *   2. Physical directional CSS properties (margin-left/right, padding-left/
 *      right, border-left/right, text-align: left|right) in web/ui/desktop.
 *   3. Hardcoded `direction: rtl|ltr` in globals.css outside explicit BiDi
 *      island / brand lockup / native window control selectors.
 *   4. Hardcoded standalone Arabic text outside i18n dictionaries and a small,
 *      explicitly documented allowlist.
 *   5. Unlocalized `toLocale*` calls (missing locale or pinned to ar/ar-EG).
 *   6. Untranslated dictionary entries in `apps/web/src/lib/i18n.ts` (`ar`
 *      entries missing Arabic; `en` entries leaking Arabic).
 *
 * Run via: `pnpm check:i18n` or `pnpm --filter @pharmaos/web check:rtl`.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../../..');

const problems = [];

function walk(dir, exts, out = []) {
  if (!statSync(dir, { throwIfNoEntry: false })) return out;
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    if (entry === 'node_modules' || entry === '.next' || entry === 'dist') continue;
    const st = statSync(full);
    if (st.isDirectory()) walk(full, exts, out);
    else if (exts.some((ext) => entry.endsWith(ext))) out.push(full);
  }
  return out;
}

function rel(file) {
  return path.relative(repoRoot, file).split(path.sep).join('/');
}

function stripComments(text, isCss = false) {
  if (isCss) return text.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '));
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
    .replace(/(^|[^:'"`\\])\/\/[^\n]*/g, '$1');
}

function isTestFile(filePath) {
  return /\.(test|spec)\.[tj]sx?$/.test(filePath);
}

// ---------------------------------------------------------------------------
// 1) Physical directional Tailwind classes
// ---------------------------------------------------------------------------
const PHYSICAL_TW_RE =
  /(?<![a-zA-Z0-9_-])(?:ml|mr|pl|pr|left|right|scroll-ml|scroll-mr|scroll-pl|scroll-pr|space-x|rounded-l|rounded-r|rounded-tl|rounded-tr|rounded-bl|rounded-br)-(?:\[[^\]]+\]|\d+(?:\.\d+)?|px|auto|full|1\/2)|(?<![a-zA-Z0-9_-])(?:text-left|text-right|border-l|border-r)(?![a-zA-Z0-9_-])/g;

const twDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];
for (const dir of twDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    if (isTestFile(file)) continue;
    const text = stripComments(readFileSync(file, 'utf8'));
    const lines = text.split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      const matches = lines[i].match(PHYSICAL_TW_RE);
      if (matches) {
        for (const m of matches) {
          problems.push(
            `[RTL Tailwind] ${rel(file)}:${i + 1} uses physical class "${m}" — use logical start/end (ms-/me-/ps-/pe-/start-/end-/text-start/text-end/gap-*)`,
          );
        }
      }
    }
  }
}

// ---------------------------------------------------------------------------
// 2) Physical directional CSS properties
// ---------------------------------------------------------------------------
const PHYSICAL_CSS_RE =
  /\b(?:margin-left|margin-right|padding-left|padding-right|border-left|border-right)\s*:|(?<![a-zA-Z0-9_-])(?:left|right)\s*:|text-align\s*:\s*(?:left|right)\b/g;

// Explicit LTR-island selectors where `direction: ltr` / `text-align: left` is required.
const CSS_ALLOWED_LINE_CONTEXT =
  /\.(?:bidi-date-input|bidi-ltr|key|mono|selected-path)\b|input\[type='date'\]|\bpre\b/;

const cssFiles = [
  ...walk(path.join(repoRoot, 'apps/web/src'), ['.css']),
  ...walk(path.join(repoRoot, 'apps/desktop/resources'), ['.html']),
];
for (const file of cssFiles) {
  const raw = readFileSync(file, 'utf8');
  const text = stripComments(raw, file.endsWith('.css'));
  const lines = text.split('\n');
  let selector = '';
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (line.includes('{')) selector = line.split('{')[0].trim();
    const matches = line.match(PHYSICAL_CSS_RE);
    if (matches) {
      // Allow text-align: left inside explicit LTR-isolated code/date/key blocks.
      const isDateOrMono =
        CSS_ALLOWED_LINE_CONTEXT.test(selector) ||
        lines
          .slice(Math.max(0, i - 10), i + 1)
          .some((prev) => CSS_ALLOWED_LINE_CONTEXT.test(prev) || /direction\s*:\s*ltr/.test(prev));
      for (const m of matches) {
        if (m.startsWith('text-align') && isDateOrMono) continue;
        problems.push(
          `[RTL CSS] ${rel(file)}:${i + 1} uses physical property "${m.trim()}" — use logical CSS (margin-inline-start/end, padding-inline-start/end, border-inline-start/end, text-align: start|end)`,
        );
      }
    }
  }
}

// ---------------------------------------------------------------------------
// 3) Hardcoded standalone `direction: rtl|ltr` in globals.css
// ---------------------------------------------------------------------------
const globalsPath = path.join(repoRoot, 'apps/web/src/app/globals.css');
if (statSync(globalsPath, { throwIfNoEntry: false })) {
  const lines = stripComments(readFileSync(globalsPath, 'utf8'), true).split('\n');
  const allowedDirectionSelectors = [
    '.bidi-date-input',
    "input[type='date']",
    '.bidi-ltr',
    '.bidi-rtl',
    '.pharma-topbar-brand',
    '.pharma-window-controls',
    '.pharma-search-result small',
  ];
  let currentBlock = '';
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (line.includes('{')) currentBlock = lines.slice(Math.max(0, i - 3), i + 1).join(' ');
    if (/direction\s*:\s*(?:rtl|ltr)/.test(line)) {
      const ok = allowedDirectionSelectors.some((sel) => currentBlock.includes(sel));
      if (!ok) {
        problems.push(
          `[RTL direction] ${rel(globalsPath)}:${i + 1} hardcodes "${line.trim()}" outside an explicit BiDi-island/brand selector`,
        );
      }
    }
  }
}

// ---------------------------------------------------------------------------
// 4) Hardcoded standalone Arabic text outside i18n dictionaries
// ---------------------------------------------------------------------------
const ARABIC_RE = /[\u0600-\u06FF]/;
const ARABIC_FILE_ALLOWLIST = new Set([
  'apps/web/src/lib/i18n.ts',
  'apps/web/src/lib/i18n-dynamic-keys.ts',
  'apps/web/src/lib/format.ts', // Currency symbols (ج.م, ر.س, ...) and Arabic list separator
  'apps/web/src/components/locale-toggle.tsx', // The language switcher glyph 'ع'
  'apps/web/src/app/layout.tsx', // Server generateMetadata before client i18n
  'packages/ui/src/date-input.tsx', // Shared DATE_FORMAT_HINT_AR constant
  'apps/mobile/src/i18n.ts',
]);

const textDirs = [
  path.join(repoRoot, 'apps/web/src'),
  path.join(repoRoot, 'packages/ui/src'),
  path.join(repoRoot, 'apps/mobile/app'),
  path.join(repoRoot, 'apps/mobile/src'),
];
for (const dir of textDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    const r = rel(file);
    if (isTestFile(file) || ARABIC_FILE_ALLOWLIST.has(r)) continue;
    const text = stripComments(readFileSync(file, 'utf8'));
    const lines = text.split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      if (ARABIC_RE.test(lines[i])) {
        problems.push(
          `[Hardcoded Arabic] ${r}:${i + 1}: "${lines[i].trim().slice(0, 80)}" — move to i18n dictionary and use t(...)`,
        );
      }
    }
  }
}

// ---------------------------------------------------------------------------
// 5) Unlocalized toLocale* calls in web/ui
// ---------------------------------------------------------------------------
const UNLOCALIZED_LOCALE_RE =
  /\.toLocale(?:String|DateString|TimeString)\(\s*(?:\)|['"](?:ar|ar-EG|en|en-US)['"])/g;

for (const dir of twDirs) {
  for (const file of walk(dir, ['.ts', '.tsx'])) {
    const r = rel(file);
    if (isTestFile(file) || r === 'apps/web/src/lib/format.ts') continue;
    const text = stripComments(readFileSync(file, 'utf8'));
    const lines = text.split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      const m = lines[i].match(UNLOCALIZED_LOCALE_RE);
      if (m) {
        problems.push(
          `[Locale Formatting] ${r}:${i + 1} calls "${m[0]}" — use formatDateTime/formatDate/formatMoney or getLocale()`,
        );
      }
    }
  }
}

// ---------------------------------------------------------------------------
// 6) Dictionary language sanity check in apps/web/src/lib/i18n.ts
// ---------------------------------------------------------------------------
const i18nPath = path.join(repoRoot, 'apps/web/src/lib/i18n.ts');
const i18nSrc = readFileSync(i18nPath, 'utf8');
function parseDict(dictName) {
  const idx = i18nSrc.search(new RegExp(`^  ${dictName}: \\{`, 'm'));
  if (idx < 0) throw new Error(`dictionary ${dictName} not found`);
  const lines = i18nSrc.slice(idx).split('\n');
  const map = new Map();
  let k = null;
  let v = [];
  for (const line of lines.slice(1)) {
    if (/^ {2}\},?/.test(line)) {
      if (k) map.set(k, v.join(' '));
      break;
    }
    const entry = line.match(/^ {4}'([^']+)':(.*)$/);
    if (entry) {
      if (k) map.set(k, v.join(' '));
      k = entry[1];
      v = [entry[2]];
    } else if (k) {
      v.push(line);
    }
  }
  if (k) map.set(k, v.join(' '));
  return map;
}

const AR_NON_ARABIC_ALLOWLIST = new Set([
  'app.name',
  'app_settings.english',
  'settings.software_license.na',
  'inventory.shelf_placeholder',
  'trust.coverage.gap_chip',
  'tills.printer_value',
  'tills.last_seen_value',
]);
const EN_ARABIC_ALLOWLIST = new Set(['app_settings.arabic']);

const ar = parseDict('ar');
const en = parseDict('en');
for (const [k, v] of ar) {
  if (!ARABIC_RE.test(v) && !AR_NON_ARABIC_ALLOWLIST.has(k)) {
    problems.push(`[i18n AR] "${k}" has no Arabic characters: ${v.trim()}`);
  }
}
for (const [k, v] of en) {
  if (ARABIC_RE.test(v) && !EN_ARABIC_ALLOWLIST.has(k)) {
    problems.push(`[i18n EN] "${k}" leaks Arabic characters: ${v.trim()}`);
  }
}

if (problems.length > 0) {
  console.error(`RTL / Localization guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log(
  'RTL & Localization guard OK — no physical directional classes/CSS, no hardcoded Arabic strings, no unlocalized toLocale* calls, dictionaries clean',
);
