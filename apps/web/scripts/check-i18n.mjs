/**
 * i18n gate (wave هـ, extended for backlog B22):
 *   1. key parity  — every key in `ar` exists in `en` and vice versa.
 *   2. token parity — the SAME set of {tokens} per key in both dictionaries
 *      (a missing token silently renders "{token}" raw to the user).
 *   3. used-key existence — every STATIC t('key') call site in src resolves.
 *   4. template-built keys (B22) — every template literal in src that lives in
 *      a dictionary namespace is treated as a key builder wherever it appears,
 *      not only when it sits directly inside a t() call. So a helper such as
 *      `const stateKey = (s) => \`devices.state.${s}\`` is checked too, and the
 *      dictionary must contain keys the template can actually produce.
 *   5. opaque t(<expr>) (B22) — a t() call whose argument is neither a string
 *      literal nor a template literal cannot be verified from the code. Those
 *      call sites must be declared in src/lib/i18n-dynamic-keys.ts with the
 *      namespace they draw from; the registry is checked against the
 *      dictionaries in both directions (no stale entries either).
 *   6. alert rules <-> text (B22) — every rule registered in the API's
 *      `_ALERT_RULES` must have `alerts.msg.<rule>` and `alerts.rule_<rule>` in
 *      both dictionaries, and every dictionary key in those namespaces must
 *      belong to a registered rule. This is the pair that shipped broken: the
 *      `backup_failed` rule raised alerts while neither dictionary had text,
 *      so the bell rendered the raw key.
 *
 * Exits 1 listing every problem found. Run via `pnpm check:i18n` / turbo.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const srcDir = path.join(here, '../src');
const source = await readFile(path.join(srcDir, 'lib/i18n.ts'), 'utf8');
const registryPath = path.join(srcDir, 'lib/i18n-dynamic-keys.ts');

function keysOf(dictName) {
  const start = source.indexOf(`${dictName}: {`);
  if (start < 0) throw new Error(`dictionary ${dictName} not found`);
  const lines = source.slice(start).split('\n');
  const keys = new Map(); // key -> joined value text (handles multi-line wraps)
  let currentKey = null;
  let currentVal = [];
  for (const line of lines.slice(1)) {
    if (/^ {4}\},/.test(line)) {
      if (currentKey) keys.set(currentKey, currentVal.join(' '));
      break;
    }
    // EXACTLY 4 spaces — continuation lines of wrapped values are indented
    // deeper and start with a quote; \s{4} would swallow them as new keys.
    const entry = line.match(/^ {4}'([^']+)':(.*)$/);
    if (entry) {
      if (currentKey) keys.set(currentKey, currentVal.join(' '));
      currentKey = entry[1];
      currentVal = [entry[2]];
    } else if (currentKey) {
      currentVal.push(line);
    }
  }
  // Final flush — the last entry may be followed by a close line whose
  // indentation differs (the dictionaries close at two spaces).
  if (currentKey) keys.set(currentKey, currentVal.join(' '));
  return keys;
}

function tokensOf(raw) {
  return new Set([...raw.matchAll(/\{(\w+)\}/g)].map((m) => m[1]));
}

const ar = keysOf('ar');
const en = keysOf('en');

const problems = [];
let ruleCount = 0;

// 1) key parity
for (const k of ar.keys()) if (!en.has(k)) problems.push(`key missing in EN: ${k}`);
for (const k of en.keys()) if (!ar.has(k)) problems.push(`key missing in AR: ${k}`);

// 2) token parity
for (const [k, arTpl] of ar) {
  const enTpl = en.get(k);
  if (enTpl === undefined) continue;
  const a = [...tokensOf(arTpl)].sort().join(',');
  const e = [...tokensOf(enTpl)].sort().join(',');
  if (a !== e) problems.push(`token mismatch for ${k}: ar=[${a}] en=[${e}]`);
}

// ---- source scan -----------------------------------------------------------
function walk(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    if (statSync(full).isDirectory()) walk(full, out);
    else if (/\.(tsx?|mjs)$/.test(entry)) out.push(full);
  }
  return out;
}

/** The argument text of the call whose '(' sits at `open` (balanced scan). */
function callArgument(text, open) {
  let depth = 0;
  let i = open;
  let quote = null;
  for (; i < text.length; i += 1) {
    const ch = text[i];
    if (quote) {
      if (ch === '\\') i += 1;
      else if (ch === quote) quote = null;
      continue;
    }
    if (ch === "'" || ch === '"' || ch === '`') {
      quote = ch;
      continue;
    }
    if (ch === '(') depth += 1;
    else if (ch === ')') {
      depth -= 1;
      if (depth === 0) return text.slice(open + 1, i);
    }
  }
  return text.slice(open + 1);
}

/** Compile `a.${x}b` into a matcher; `prefix` is the literal before the first ${. */
function templateMatcher(template) {
  const parts = template.split(/\$\{[^}]*\}/);
  const prefix = parts[0];
  const escaped = parts.map((p) => p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  return { prefix, re: new RegExp(`^${escaped.join('[\\s\\S]*?')}$`) };
}

function isDictionaryNamespace(prefix) {
  if (!/^[a-z][\w]*\./.test(prefix)) return false;
  return [...ar.keys()].some((k) => k.startsWith(prefix));
}

const usedLiteral = new Map(); // key -> file
const templates = []; // { file, template, prefix, re }
const opaque = []; // { file, expr }

for (const file of walk(srcDir)) {
  // Keep registry entries portable across Windows and POSIX runners.
  const rel = path.relative(srcDir, file).split(path.sep).join('/');
  if (rel === 'lib/i18n.ts' || rel === 'lib/i18n-dynamic-keys.ts') {
    continue;
  }
  const raw = readFileSync(file, 'utf8');
  // Comments are documentation, not call sites: a `t(\`a.${x}\`)` shown in a
  // doc comment must not be checked as code.
  const text = raw.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:'"`\\])\/\/[^\n]*/g, '$1');

  // static keys
  for (const m of text.matchAll(/\bt\(\s*'([^']+)'/g)) {
    if (!usedLiteral.has(m[1])) usedLiteral.set(m[1], rel);
  }

  // every template literal in the file (B22 rule 4) — not just inside t()
  for (const m of text.matchAll(/`([^`]*)`/g)) {
    const body = m[1];
    if (!body.includes('${')) continue;
    const { prefix, re } = templateMatcher(body);
    if (!isDictionaryNamespace(prefix)) continue;
    templates.push({ file: rel, template: body, prefix, re });
  }

  // opaque t(<expr>) call sites (B22 rule 5)
  for (const m of text.matchAll(/\bt\(/g)) {
    const whole = callArgument(text, m.index + 1);
    let depth = 0;
    let cut = whole.length;
    let q = null;
    for (let i = 0; i < whole.length; i += 1) {
      const ch = whole[i];
      if (q) {
        if (ch === '\\') i += 1;
        else if (ch === q) q = null;
        continue;
      }
      if (ch === "'" || ch === '"' || ch === '`') q = ch;
      else if ('([{'.includes(ch)) depth += 1;
      else if (')]}'.includes(ch)) depth -= 1;
      else if (ch === ',' && depth === 0) {
        cut = i;
        break;
      }
    }
    const arg = whole.slice(0, cut).trim();
    if (!arg) continue;
    if (/^'[^']*'$/.test(arg) || /^"[^"]*"$/.test(arg)) continue; // static key: check 3
    // Every literal and every template inside the argument is verifiable on
    // its own, so a call like t(a ? 'x' : 'y') needs no registry entry. Only an
    // argument that carries NO literal at all (a bare variable, a property, a
    // call returning a key) cannot be checked from the code.
    // Only key-shaped literals are dictionary keys; a comparison or an error
    // code inside the same expression ('adjust', 'E-SYS-001') is not one.
    const literals = [...arg.matchAll(/(['"])((?:\\.|(?!\1)[^\\])*)\1/g)]
      .map((m) => m[2])
      .filter((lit) => /^[a-z][\w]*\.[\w.]+$/.test(lit));
    const argTemplates = [...arg.matchAll(/`([^`]*)`/g)].map((m) => m[1]);
    if (literals.length || argTemplates.length) {
      for (const lit of literals) {
        if (!ar.has(lit) && !en.has(lit)) {
          problems.push(`used but undefined key: ${lit} (${rel})`);
        }
      }
      for (const body of argTemplates) {
        const { prefix, re } = templateMatcher(body);
        if (![...ar.keys()].some((k) => re.test(k))) {
          problems.push(`template t(\`${body}\`) in ${rel} matches no dictionary key`);
        }
        if (!isDictionaryNamespace(prefix) && !re.test('')) {
          problems.push(`template \`${body}\` in ${rel} is outside every dictionary namespace`);
        }
      }
      continue;
    }
    opaque.push({ file: rel, expr: arg.replace(/\s+/g, ' ') });
  }
}

// 3) used-key existence
for (const [key, file] of usedLiteral) {
  if (!ar.has(key) && !en.has(key)) problems.push(`used but undefined key: ${key} (${file})`);
}

// 4) template-built keys must be able to produce real dictionary keys, and
// every dictionary key in their namespace must be reachable through them.
for (const { file, template, prefix, re } of templates) {
  const reachable = [...ar.keys()].filter((k) => re.test(k));
  if (reachable.length === 0) {
    problems.push(`template t(\`${template}\`) in ${file} matches no dictionary key`);
    continue;
  }
  for (const k of ar.keys()) {
    if (k.startsWith(prefix) && !re.test(k)) {
      problems.push(
        `dictionary key ${k} is unreachable: template \`${template}\` (${file}) cannot build it`,
      );
    }
  }
}

// 5) opaque t(<expr>) must be declared in the registry
const registry = [];
if (statSync(registryPath, { throwIfNoEntry: false })) {
  const reg = readFileSync(registryPath, 'utf8');
  for (const m of reg.matchAll(
    /\{\s*file:\s*'([^']+)',\s*expr:\s*'([^']+)',\s*namespace:\s*'([^']+)'/g,
  )) {
    registry.push({ file: m[1], expr: m[2], namespace: m[3] });
  }
} else {
  problems.push('missing src/lib/i18n-dynamic-keys.ts registry');
}

const registered = new Set(registry.map((r) => `${r.file}::${r.expr}`));
for (const { file, expr } of opaque) {
  if (!registered.has(`${file}::${expr}`)) {
    problems.push(
      `unverifiable t(${expr}) in ${file} — declare it in lib/i18n-dynamic-keys.ts ` +
        'or pass a template literal so the key is checked',
    );
  }
}
for (const entry of registry) {
  const ns = entry.namespace;
  if (
    ![...ar.keys()].some((k) => k.startsWith(ns)) ||
    ![...en.keys()].some((k) => k.startsWith(ns))
  ) {
    problems.push(`registry namespace ${ns} (${entry.file}) has no dictionary keys`);
  }
  if (!opaque.some((o) => o.file === entry.file && o.expr === entry.expr)) {
    problems.push(`stale registry entry: ${entry.file} no longer calls t(${entry.expr})`);
  }
}

// 6) alert rule registry <-> dictionary, both directions
const alertsService = path.join(
  here,
  '../../../apps/api/src/pharmaos_api/services/alerts_service.py',
);
if (!statSync(alertsService, { throwIfNoEntry: false })) {
  problems.push('missing apps/api/.../alerts_service.py — cannot check alert rule text');
} else {
  const svc = readFileSync(alertsService, 'utf8');
  const block = svc.slice(svc.indexOf('_ALERT_RULES: dict'));
  const body = block.slice(0, block.indexOf('\n}\n'));
  const rules = [...body.matchAll(/^ {4}"([a-z_]+)":/gm)].map((m) => m[1]);
  if (rules.length === 0) problems.push('no alert rules parsed from _ALERT_RULES');
  for (const rule of rules) {
    for (const key of [`alerts.msg.${rule}`, `alerts.rule_${rule}`]) {
      if (!ar.has(key) || !en.has(key)) {
        problems.push(`alert rule ${rule} has no dictionary text: ${key}`);
      }
    }
  }
  for (const key of ar.keys()) {
    const m = key.match(/^alerts\.(?:msg\.|msg_|rule_)([a-z_]+)$/);
    if (m && !rules.includes(m[1])) {
      problems.push(`dictionary text ${key} belongs to no registered alert rule`);
    }
  }
  ruleCount = rules.length;
}

if (problems.length) {
  for (const p of problems) console.error(p);
  process.exit(1);
}
process.stdout.write(
  `i18n gate OK — ${ar.size} keys in both dictionaries, tokens aligned, ` +
    `${usedLiteral.size} static + ${templates.length} template-built keys resolve, ` +
    `${opaque.length} server-supplied key sources declared, ` +
    `${ruleCount} alert rules carry text both ways\n`,
);
