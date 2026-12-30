// The manifest and the lock are two statements about the same dependency set, and nothing
// compared them until this gate existed.
//
// WHY. apps/api/requirements.lock sat unchanged from 20 Dec while pyproject.toml gained
// dependencies on top of it. The QA environment installs from the LOCK, offline, so the
// wheelhouse never had the new packages and the install failed on a clean machine with
// "Could not find a version that satisfies the requirement pdfplumber==0.11.10 (from
// versions: none)" - while the developer machine, built from the manifest, was fine. A
// stale lock is a "works on my machine" defect that only fires somewhere else.
//
// WHAT THIS IS NOT: a resolver. It does not ask whether the pins are installable or
// whether the lock's transitive set is complete - uv does that. It answers one question:
// does every dependency the manifest declares appear in the lock, at the version the
// manifest asks for? That is the disagreement a human introduces and a machine can catch.
//
// Exit: 0 in agreement, 1 on a finding, 2 when either file cannot be read (an abstention,
// never a pass - a gate that cannot measure is not a green gate).
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(fileURLToPath(import.meta.url), '..', '..', '..');
const MANIFEST = join(ROOT, 'apps', 'api', 'pyproject.toml');
const LOCK = join(ROOT, 'apps', 'api', 'requirements.lock');
const DEV_LOCK = join(ROOT, 'apps', 'api', 'requirements-dev.lock');

/** name -> pinned version or null, from a PEP 508 requirement string. */
function parseRequirement(spec) {
  const cleaned = spec
    .trim()
    .replace(/^["']|["']$/g, '')
    .trim();
  if (!cleaned) return null;
  const m = /^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?\s*(?:===|==)\s*([A-Za-z0-9_.+!-]+)/.exec(cleaned);
  if (m) return { name: m[1].toLowerCase().replace(/_/g, '-'), version: m[2] };
  const bare = /^([A-Za-z0-9_.-]+)/.exec(cleaned);
  return bare ? { name: bare[1].toLowerCase().replace(/_/g, '-'), version: null } : null;
}

/**
 * Every requirement the manifest declares.
 *
 * A regex for `dependencies = [...]` is not enough: the arrays are multi-line, they contain
 * nested brackets in environment markers, and the dev pins live under a different key in
 * [project.optional-dependencies]. So this walks the brackets properly - a gate that reads
 * two of sixteen declarations and calls the set agreed is the defect it exists to catch.
 */
function manifestRequirements(text) {
  // ONLY [project].dependencies. The lock is the RUNTIME set; the dev pins (pytest, ruff,
  // mypy...) are primed separately by tools/qa-env.ps1 and are not in it, and every other
  // `= [` array in this file is tool configuration - ignore lists, select lists - whose
  // members are not packages at all. Reading those produced "src", "e", "b008" as
  // dependencies when this gate was first written, which is its own small lesson: the
  // population has to be the thing the claim is about.
  const sectionRe = /^\[([^\]]+)\]\s*$/gm;
  const sections = [];
  let m;
  while ((m = sectionRe.exec(text)) !== null) {
    sections.push({ name: m[1].trim(), start: m.index + m[0].length });
  }
  const project = sections.find((sec) => sec.name === 'project');
  if (!project) return [];
  const next = sections.find((sec) => sec.start > project.start);
  const body = text.slice(project.start, next ? next.start - 1 : text.length);

  const keyIdx = body.search(/^\s*dependencies\s*=\s*\[/m);
  if (keyIdx === -1) return [];
  const start = body.indexOf('[', keyIdx);
  let depth = 0;
  let end = -1;
  for (let i = start; i < body.length; i += 1) {
    const ch = body[i];
    if (ch === '[') depth += 1;
    else if (ch === ']') {
      depth -= 1;
      if (depth === 0) {
        end = i;
        break;
      }
    }
  }
  if (end === -1) return [];
  const out = [];
  for (const raw of body.slice(start + 1, end).split('\n')) {
    const line = raw.replace(/#.*$/, '').trim().replace(/,$/, '').trim();
    if (!line) continue;
    const req = parseRequirement(line);
    if (req) out.push(req);
  }
  return out;
}

/**
 * The dev extra's requirements, from [project.optional-dependencies]'s `dev` array.
 *
 * The same two-statement problem as the runtime set, one layer out: the QA environment used to
 * prime a hand-maintained list of dev pins that named most of the extra and missed
 * time-machine, so a clean runner failed to install apps/api[dev] after filling a wheelhouse.
 * A list in a script is not a source; the extra is.
 */
function devExtraRequirements(text) {
  const sectionRe = /^\[([^\]]+)\]\s*$/gm;
  const sections = [];
  let m;
  while ((m = sectionRe.exec(text)) !== null) {
    sections.push({ name: m[1].trim(), start: m.index + m[0].length });
  }
  const idx = sections.findIndex((sec) => sec.name === 'project.optional-dependencies');
  if (idx === -1) return [];
  const startAt = sections[idx].start;
  const next = sections[idx + 1];
  const body = text.slice(startAt, next ? next.start - 1 : text.length);
  const keyIdx = body.search(/^\s*dev\s*=\s*\[/m);
  if (keyIdx === -1) return [];
  const start = body.indexOf('[', keyIdx);
  let depth = 0;
  let end = -1;
  for (let i = start; i < body.length; i += 1) {
    const ch = body[i];
    if (ch === '[') depth += 1;
    else if (ch === ']') {
      depth -= 1;
      if (depth === 0) {
        end = i;
        break;
      }
    }
  }
  if (end === -1) return [];
  const out = [];
  for (const raw of body.slice(start + 1, end).split('\n')) {
    const line = raw.replace(/#.*$/, '').trim().replace(/,$/, '').trim();
    if (!line) continue;
    const req = parseRequirement(line);
    if (req) out.push(req);
  }
  return out;
}

/** name -> version, from the lock's `name==version` lines. */
function lockPins(text) {
  const pins = new Map();
  for (const line of text.split('\n')) {
    const m = /^([A-Za-z0-9_.-]+)==([^\s\\]+)/.exec(line);
    if (m) pins.set(m[1].toLowerCase().replace(/_/g, '-'), m[2]);
  }
  return pins;
}

function main() {
  let manifestText;
  let lockText;
  let devLockText;
  try {
    manifestText = readFileSync(MANIFEST, 'utf8');
    lockText = readFileSync(LOCK, 'utf8');
    devLockText = readFileSync(DEV_LOCK, 'utf8');
  } catch (error) {
    console.error(`REFUSING a verdict: ${error.message}`);
    return 2;
  }

  const declared = manifestRequirements(manifestText);
  const pins = lockPins(lockText);
  if (!declared.length) {
    console.error('REFUSING a verdict: the manifest declares no dependencies this gate could read');
    return 2;
  }
  if (!pins.size) {
    console.error('REFUSING a verdict: the lock holds no pins this gate could read');
    return 2;
  }

  const devDeclared = devExtraRequirements(manifestText);
  const devPins = lockPins(devLockText);
  if (!devDeclared.length) {
    console.error('REFUSING a verdict: the manifest declares no dev extra this gate could read');
    return 2;
  }
  if (!devPins.size) {
    console.error('REFUSING a verdict: the dev lock holds no pins this gate could read');
    return 2;
  }

  const findings = [];
  for (const { name, version } of declared) {
    if (!pins.has(name)) {
      findings.push(`${name}: declared in pyproject.toml, absent from requirements.lock`);
      continue;
    }
    if (version && pins.get(name) !== version) {
      findings.push(
        `${name}: pyproject.toml asks for ${version}, requirements.lock pins ${pins.get(name)}`,
      );
    }
  }

  for (const { name, version } of devDeclared) {
    if (!devPins.has(name)) {
      findings.push(
        `${name}: declared in pyproject.toml's dev extra, absent from requirements-dev.lock`,
      );
      continue;
    }
    if (version && devPins.get(name) !== version) {
      findings.push(
        `${name}: pyproject.toml asks for ${version}, requirements-dev.lock pins ${devPins.get(name)}`,
      );
    }
  }

  if (findings.length) {
    console.error(`✖ ${findings.length} disagreement(s) between the manifest and the lock:`);
    for (const f of findings) console.error(`  ${f}`);
    console.error(
      '  Regenerate the runtime lock: uv pip compile pyproject.toml --universal --generate-hashes --python-version 3.12 -o requirements.lock',
    );
    console.error(
      '  Regenerate the dev lock:     uv pip compile pyproject.toml --extra dev --universal --generate-hashes --python-version 3.12 -o requirements-dev.lock',
    );
    return 1;
  }
  console.log(
    `✓ lock-matches-manifest: ${declared.length} runtime and ${devDeclared.length} dev requirement(s) all present in their locks at the declared version`,
  );
  return 0;
}

process.exit(main());
