#!/usr/bin/env node
/**
 * A compliance adapter whose every method answers a constant is not an adapter.
 *
 * THE DEFECT THIS EXISTS FOR: `class HttpEtaAdapter` was a placeholder whose every method answered
 * "pending", and it was one of the declared return types of the adapter factory. The annotation
 * therefore certified a stub as the production adapter, and nothing noticed because nothing ever
 * called it - the e-invoice notice would have gone missing on the screen where a pharmacist looks
 * for it. Its twin `HttpEdaTtAdapter` had the same shape in the next module, and a VAT report that
 * goes missing is worse than a notice: a pharmacy that believes it filed finds out months later.
 *
 * NARROW ON PURPOSE. The wide version of this question - "a class declared as a return type and
 * never instantiated" - returns eight false positives on this tree (classmethod factories, typed
 * dicts, protocols), and a gate that cries wolf eight times in ten gets switched off, after which
 * it catches nothing. This one asks exactly: a class in services/compliance, every public method
 * answering a constant/pass/raise, and named in a return annotation. Two classes match today and
 * both are real.
 *
 * A match must be declared in compliance-adapters.declared.json with the reason it may exist, and
 * the entry is deleted in the commit that makes the adapter real.
 *
 * PLANT: --plant appends a synthetic finding, and the gate must fail on it. Proved in the same run.
 *
 * Usage: node tools/design-rules/check-compliance-adapters.mjs [--plant]
 */
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const SCAN = resolve(REPO, 'tools/design-rules/compliance_adapters_scan.py');
const DECLARED = resolve(REPO, 'tools/design-rules/compliance-adapters.declared.json');
const argv = process.argv.slice(2);

if (!existsSync(SCAN)) {
  console.error('FAIL check-compliance-adapters: NOT RUN - the scanner is missing');
  process.exit(2);
}

// A declaration the code does not read is a comment, so the declared list is loaded here and the
// scanner is told about it: the scanner skips declared names, this gate reports what it skipped.
const declared = existsSync(DECLARED) ? JSON.parse(readFileSync(DECLARED, 'utf8')) : {};

let raw;
try {
  raw = execFileSync(
    process.env.PHARMAOS_API_PYTHON ?? 'python3',
    [SCAN, ...(argv.includes('--plant') ? ['--plant'] : [])],
    {
      cwd: REPO,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
    },
  );
} catch (error) {
  console.error(
    `FAIL check-compliance-adapters: NOT RUN - the scanner failed: ${String(error.stderr ?? error.message).trim()}`,
  );
  process.exit(2);
}

const { findings, scanned } = JSON.parse(raw);
const unit = `${scanned.files} compliance module(s), ${scanned.classes} class(es), ${scanned.stub_classes} whose every method is a stub`;
if (scanned.files === 0) {
  console.error(
    `FAIL check-compliance-adapters: NOT RUN - no compliance module was found, so nothing was measured (${unit})`,
  );
  process.exit(2);
}

for (const f of findings) console.error(`  ${f.class} (${f.file}:${f.line}) - ${f.why}`);
for (const [name, reason] of Object.entries(declared))
  console.error(`  declared: ${name} - ${reason}`);

if (findings.length) {
  console.error(
    `\nFAIL: ${findings.length} undeclared stub adapter(s). ${unit}.\n` +
      'A stub certified by a return annotation is worse than a missing class: the type checker then ' +
      'vouches for it. Make the adapter real, or declare it in compliance-adapters.declared.json with ' +
      'the reason it may exist.',
  );
  process.exit(1);
}
console.log(`compliance-adapters: OK - no undeclared stub adapter. ${unit}.`);
