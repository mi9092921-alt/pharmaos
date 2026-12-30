// The production build trusts the vendor key and nothing we hold - checked as a MECHANISM.
//
// The old check asked whether the rehearsal kid appeared in vendor_key.py on this branch and not on the
// release branch. It was the right question about the wrong thing: the key sat in the production trust dict
// with a comment saying "must never reach the release branch", the comment named this gate, and this gate was
// one of nine that nothing invoked. The enforcement chain was a comment pointing at a gate that never ran.
//
// And it judged the wrong tree. "Not on the release branch" is green on the branch that is about to become
// the release branch. So it now reads the PRODUCTION TRUST SET itself, on this tree and on the release ref,
// and asks what a build from there would trust.
//
// Five parts, because a rule that survives the next person is structural:
//   1. THE PRODUCTION TRUST SET AT HEAD carries no key we hold, and it carries the vendor kid by name. A set
//      may hold more than one vendor kid - that is a rotation - so the size is not the question; what must
//      never appear is a kid whose private half is in devtools or in this sandbox. Empty is only correct on a
//      ref that predates the baked key, and such a build refuses to verify rather than trusting a key we can
//      sign against.
//   2. THE PRODUCTION TRUST SET ON THE RELEASE REF, read from git rather than from the working tree.
//   3. NOTHING IN THE PRODUCTION IMPORT GRAPH REACHES licensing/dev_keys.py. Walked through the imports, not
//      grepped for the string: a grep finds a docstring, an import graph finds a dependency.
//   4. THE ARTIFACT DOES NOT CONTAIN IT. In Python an unimported module is still on disk in the shipped app,
//      so the module boundary is only real if the packager excludes the file and the built tree has no copy.
//      This is the step that makes "dev-only" true rather than intended.
//   5. THE STARTUP ASSERTION REFUSES: two keys, no key, and a one-key set holding a key we hold. Proven by
//      handing it planted sets, not by reading the code that calls it.
//
// Usage: node tools/design-rules/check-rehearsal-key.mjs [--plant] [--release origin/main] [--require-artifact]
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const API = resolve(REPO_ROOT, 'apps/api');
const SRC = resolve(API, 'src/pharmaos_api');
const REL = 'apps/api/src/pharmaos_api/licensing';
const VENDOR = resolve(SRC, 'licensing/vendor_key.py');
const DEV = resolve(API, 'devtools/dev_keys.py');
const SPEC = resolve(REPO_ROOT, 'installer/pharmaos-api.spec');
const ARTIFACT = resolve(REPO_ROOT, 'dist/pharmaos-api');

const argv = process.argv.slice(2);
const opt = (name, fallback) => {
  const i = argv.indexOf(`--${name}`);
  return i === -1 ? fallback : argv[i + 1];
};
const plant = argv.includes('--plant');
const requireArtifact = argv.includes('--require-artifact');
const RELEASE = opt('release', 'origin/main');

const problems = [];
const report = [];

const walk = (dir) => {
  if (!existsSync(dir)) return [];
  const out = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    let st;
    try {
      st = statSync(p);
    } catch {
      continue;
    }
    if (st.isDirectory()) out.push(...walk(p));
    else out.push(p);
  }
  return out;
};

const kidsIn = (text) => [...text.matchAll(/"([0-9a-f]{8})":/g)].map((m) => m[1]);
const devKids = kidsIn(readFileSync(DEV, 'utf8'));
const vendorKidIn = (text) => text.match(/^VENDOR_KID\s*=\s*"([0-9a-f]{8})?"/m)?.[1] ?? '';

// Judge a production trust dict: at most one entry, not ours, and named as the vendor kid.
const judge = (label, text, { planted = false } = {}) => {
  const body = text.slice(
    text.indexOf('VENDOR_LICENSE_PUBLIC_KEYS'),
    text.indexOf('def vendor_key_ring'),
  );
  const entries = [...body.matchAll(/^\s{4}"([0-9a-f]{8})":/gm)].map((m) => m[1]);
  const vendorKid = vendorKidIn(text);
  if (planted) entries.push('2b5c2c97');
  const held = entries.filter((kid) => devKids.includes(kid));
  if (held.length > 0) {
    problems.push(
      `${label}: the production trust set carries ${held.join(', ')}, a key we hold (it is in licensing/dev_keys.py) - a build from this tree can be licensed by us`,
    );
  } else if (entries.length === 0 && vendorKid) {
    problems.push(
      `${label}: VENDOR_KID names ${vendorKid} but the trust set is empty - the assertion would refuse every production start`,
    );
  } else if (entries.length === 0) {
    report.push(
      `${label}: empty, and VENDOR_KID is empty with it - a ref that predates the baked vendor key, where an empty set fails closed`,
    );
  } else if (!vendorKid) {
    problems.push(
      `${label}: the production trust set carries ${entries.join(', ')} but VENDOR_KID is empty - the assertion has no kid to name, so every production start refuses`,
    );
  } else if (!entries.includes(vendorKid)) {
    problems.push(
      `${label}: the production trust set carries ${entries.join(', ')}, not the named vendor kid (${vendorKid})`,
    );
  } else {
    report.push(
      `${label}: trusts the vendor kid (${vendorKid})${entries.length > 1 ? ` and ${entries.length - 1} rotation kid(s)` : ''}, and no key we hold`,
    );
  }
};

// 1. this tree.
const vendor = readFileSync(VENDOR, 'utf8');
judge('HEAD', vendor, { planted: plant });

// 2. the release ref, from git.
try {
  const releaseVendor = execFileSync('git', ['show', `${RELEASE}:${REL}/vendor_key.py`], {
    cwd: REPO_ROOT,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  judge(`release ref ${RELEASE}`, releaseVendor);
} catch (error) {
  problems.push(
    `cannot read the production trust set on ${RELEASE} (${
      String(error.stderr ?? error.message)
        .trim()
        .split('\n')[0]
    }) - the release tree is the one that ships`,
  );
}

// 3. the production import graph.
const seen = new Set();
const stack = [resolve(SRC, 'main.py')];
const reaches = [];
while (stack.length) {
  const file = stack.pop();
  if (seen.has(file)) continue;
  seen.add(file);
  let body = '';
  try {
    body = readFileSync(file, 'utf8');
  } catch {
    continue;
  }
  for (const m of body.matchAll(/^\s*(?:from|import)\s+pharmaos_api\.([\w.]+)/gm)) {
    const mod = m[1].replace(/\./g, '/');
    const target = resolve(SRC, `${mod}.py`);
    if (target === DEV) reaches.push(file.replace(`${SRC}/`, ''));
    stack.push(target);
    stack.push(resolve(SRC, mod, '__init__.py'));
  }
}
if (reaches.length > 0) {
  problems.push(
    `the production import graph reaches licensing/dev_keys.py from ${reaches.join(', ')}`,
  );
} else {
  report.push(
    `production import graph: ${seen.size} module(s) walked, licensing/dev_keys.py not reachable`,
  );
}

// 4. THE ARTIFACT CANNOT CONTAIN IT, BY CONSTRUCTION. The module lives outside src/pharmaos_api, so no wheel
// and no frozen build can carry it: a structural fact, not a build setting the next subpackage can undo. The
// spec exclusion stays as a second lock, and the artifact scan proves the construction holds.
const SRC_FILES = walk(SRC);
if (SRC_FILES.length === 0) {
  console.log(
    `FAIL: the walk found no source under ${SRC} - a glob that stopped matching is not a clean tree`,
  );
  process.exit(1);
}
const strayInPackage = SRC_FILES.filter((f) => /(^|\/)dev_keys\.py$/.test(f));
if (strayInPackage.length > 0) {
  problems.push(
    `licensing/dev_keys.py is back inside the package (${strayInPackage.map((f) => f.replace(`${REPO_ROOT}/`, '')).join(', ')}) - a wheel built from this tree would contain the rehearsal PEM`,
  );
} else if (!existsSync(DEV)) {
  problems.push(
    'apps/api/devtools/dev_keys.py is missing - the keys we hold have to live somewhere outside the package',
  );
} else {
  report.push(
    'structure: no dev_keys.py anywhere under src/pharmaos_api, and apps/api/devtools/dev_keys.py holds the keys we hold',
  );
}
const spec = readFileSync(SPEC, 'utf8');
if (!/excludes\s*=\s*\[[^\]]*"pharmaos_api\.licensing\.dev_keys"/s.test(spec)) {
  problems.push(
    'installer/pharmaos-api.spec no longer excludes pharmaos_api.licensing.dev_keys - a second lock, and it should stay',
  );
} else {
  report.push(
    'packager: installer/pharmaos-api.spec still excludes pharmaos_api.licensing.dev_keys (second lock; the move is the mechanism)',
  );
}
const wheels = [
  ...walk(ARTIFACT).filter((f) => f.endsWith('.whl')),
  ...walk(resolve(REPO_ROOT, 'dist')).filter((f) => f.endsWith('.whl')),
  ...walk(resolve(API, 'dist')).filter((f) => f.endsWith('.whl')),
];
for (const wheel of wheels) {
  const listing = execFileSync(
    'python3',
    ['-c', 'import sys,zipfile;print("\n".join(zipfile.ZipFile(sys.argv[1]).namelist()))', wheel],
    { encoding: 'utf8' },
  );
  const hits = listing.split('\n').filter((n) => /dev_keys|known_ours/.test(n));
  if (hits.length) {
    problems.push(
      `the wheel ${wheel.replace(`${REPO_ROOT}/`, '')} contains ${hits.join(', ')} - the move out of the package did not take effect`,
    );
  } else {
    report.push(
      `artifact: wheel ${wheel.replace(`${REPO_ROOT}/`, '')} contains no dev-only module`,
    );
  }
}
const frozen = walk(ARTIFACT).filter((f) => !f.endsWith('.whl'));
if (frozen.length) {
  const carrying = frozen.filter((f) => {
    try {
      const bytes = readFileSync(f);
      return bytes.includes('5d94b0e5') || bytes.includes('2b5c2c97');
    } catch {
      return false;
    }
  });
  if (carrying.length) {
    problems.push(
      `the frozen build contains a key we hold (${carrying.map((f) => f.replace(`${REPO_ROOT}/`, '')).join(', ')})`,
    );
  } else {
    report.push(`artifact: ${frozen.length} file(s) in dist/pharmaos-api, no key we hold`);
  }
}
if (wheels.length === 0 && frozen.length === 0) {
  if (requireArtifact) {
    problems.push(
      'no built artifact (dist/pharmaos-api or a wheel) - the release pipeline must run this with an artifact',
    );
  } else {
    report.push(
      'artifact: NOT CHECKED - no build in this tree (no dist/pharmaos-api, no wheel); the release pipeline runs this with --require-artifact',
    );
  }
}

// 5. THE STARTUP ASSERTION, PROVEN BY RUNNING IT - not by reading where it lives.
//
// This arm used to fall back to a shape check when the API's dependencies were absent, and that fallback went
// RED on the tree that moved the assertion into the lifespan handler: it was looking for identifiers in
// vendor_key.py, so it measured a location. A guard coupled to a location is green because the code is where
// it looked and red because it is not - neither state says whether a production build refuses.
//
// The decision now lives in pharmaos_api/licensing/trust_policy.py, which imports nothing but the standard
// library, so this runs everywhere: four trust sets, and the answer for each one.
const probe = [
  'import sys',
  `sys.path.insert(0, ${JSON.stringify(resolve(API, 'src'))})`,
  'from pharmaos_api.licensing.trust_policy import refusal_reason',
  "cases = {'one-dev-key': (['2b5c2c97'], 'vendor01'), 'dev-key-named-vendor': (['2b5c2c97'], '2b5c2c97'), 'no-key': ([], 'vendor01'), 'vendor-key': (['vendor01'], 'vendor01'), 'vendor-plus-rotation': (['vendor01', 'vendor02'], 'vendor01'), 'vendor-plus-held': (['vendor01', '5d94b0e5'], 'vendor01'), 'unnamed-vendor': ([], '')}",
  'for label, (kids, vendor) in cases.items():',
  "    print(label, 'REFUSED' if refusal_reason(kids, vendor) else 'ACCEPTED')",
].join('\n');
let assertion = '';
try {
  assertion = execFileSync('python3', ['-c', probe], {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  });
} catch (error) {
  assertion = `${String(error.stdout ?? '')}${String(error.stderr ?? '')}`;
}
const refused = (label) => new RegExp(`^${label} REFUSED$`, 'm').test(assertion);
const accepted = (label) => new RegExp(`^${label} ACCEPTED$`, 'm').test(assertion);
const MUST_REFUSE = [
  'one-dev-key',
  'dev-key-named-vendor',
  'no-key',
  'vendor-plus-held',
  'unnamed-vendor',
];
const MUST_ACCEPT = ['vendor-key', 'vendor-plus-rotation'];
if (!refused('one-dev-key') && /ModuleNotFound|SyntaxError/.test(assertion)) {
  problems.push(
    `the startup assertion cannot be run here and the probe says why: ${String(assertion).trim().split('\n').pop().slice(0, 120)}`,
  );
} else {
  for (const label of MUST_REFUSE) {
    if (!refused(label))
      problems.push(`the startup assertion ACCEPTED a ${label} trust set - it must refuse`);
  }
  for (const label of MUST_ACCEPT) {
    if (!accepted(label))
      problems.push(`the startup assertion REFUSED a ${label} trust set - it must start`);
  }
  if (MUST_REFUSE.every(refused) && MUST_ACCEPT.every(accepted)) {
    report.push(
      'startup assertion: refuses no key, a key we hold (alone or beside the vendor kid), and an unnamed set; accepts the named vendor kid and a rotation beside it',
    );
  }
}

if (plant) {
  // The plant: a second key added to the production dict must be caught by part 1.
  const planted = problems.some((p) => p.startsWith('HEAD: the production trust set carries'))
    ? 'CAUGHT'
    : 'NOT CAUGHT';
  console.log(`self-test: planted second key ${planted}`);
  process.exit(planted === 'CAUGHT' ? 0 : 1);
}

for (const line of report) console.log(`  ${line}`);
if (problems.length > 0) {
  for (const p of problems) console.error(`FAIL ${p}`);
  process.exit(1);
}
console.log(
  'check-rehearsal-key: OK - the vendor kid and nothing we hold, in the source tree and on the release ref, absent from the artifact, and a startup that refuses anything else',
);
