/**
 * P5-M5, AS CODE: a build that cannot verify a single licence is not shippable.
 *
 * apps/api/src/pharmaos_api/licensing/vendor_key.py says, in a docstring, "the packaging gate (P5-M5)
 * refuses to ship a build whose map is empty". Until 22 Dec 2026 that mechanism did not exist: the only
 * check nearby is check-rehearsal-key.mjs, which judges the SOURCE tree and explicitly accepts an empty
 * map as the correct pre-launch state. A sentence that reads like a guarantee, next to a check that would
 * be cited as it, is worse than no sentence.
 *
 * WHAT THIS IS FOR: the publish path. Building an installer for a rehearsal is not shipping, so this is
 * not wired into the build job - it is the gate a release step must run against the tree or the artifact
 * it is about to publish. It exits 0 on this tree since 23 Dec 2026, when the vendor keypair was generated
 * and its public half baked; before that it exited 1, which was the correct answer then.
 *
 * THE RULE IS AN ALLOWLIST, AND IT WAS A DENYLIST UNTIL 30 DEC 2026. It refused HELD_KIDS - the kids
 * whose private halves we hold - which passes every key nobody has thought of. That mattered the day a
 * rehearsal build needed a licence it could activate on a hosted runner: a keypair generated inside that
 * job has a kid that is by definition not in HELD_KIDS, so the patched artifact would have passed this
 * gate looking exactly like the artifact a pharmacy downloads. So the question is no longer "is this a
 * key we hold" but "is this a key this business deliberately put there": the trust set may carry
 * VENDOR_KID and the kids declared in ROTATION_KIDS, and nothing else. A rotation declares its outgoing
 * kid in trust_policy.ROTATION_KIDS; a key invented by a build job is refused by not being declared.
 *
 * Usage:
 *   node tools/check-packaged-trust.mjs                 # this tree
 *   node tools/check-packaged-trust.mjs --file <path>   # another checkout's vendor_key.py
 *   node tools/check-packaged-trust.mjs --plant         # prove every way it must go red, and the two it must not
 */
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

// THE SHIPPED FILE IS RESOLVED FROM THIS SCRIPT, NOT FROM WHERE IT WAS CALLED. The register runs its gates
// from apps/web, and a cwd-relative path made this gate die on ENOENT there - so the gate that reads the
// baked vendor key was red from its first run in the register while passing from the repository root, the
// same defect check-enum-in-dom had an hour earlier. A path is a fact about the tree, not about the caller.
const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const VENDOR = resolve(REPO_ROOT, 'apps/api/src/pharmaos_api/licensing/vendor_key.py');
const POLICY = resolve(
  dirname(fileURLToPath(import.meta.url)),
  '../apps/api/src/pharmaos_api/licensing/trust_policy.py',
);

/** The kids whose private halves we hold, read from the rule that refuses them rather than listed twice. */
function heldKids() {
  const text = readFileSync(POLICY, 'utf8');
  const set = /^HELD_KIDS[^=]*=\s*frozenset\(\{([^}]*)\}\)/m.exec(text);
  if (!set) {
    console.error(
      'FAIL  cannot read HELD_KIDS from licensing/trust_policy.py - the gate cannot name the keys we hold',
    );
    return null;
  }
  return [...set[1].matchAll(/"([0-9a-f]{8})"/g)].map((m) => m[1]);
}

function rotationKids() {
  const text = readFileSync(POLICY, 'utf8');
  const set = /^ROTATION_KIDS[^=]*=\s*frozenset\(\{([^}]*)\}\)/m.exec(text);
  if (!set) return [];
  return [...set[1].matchAll(/"([0-9a-f]{8})"/g)].map((m) => m[1]);
}

/** The map and the kid, read the way the runtime reads them: the dict literal and VENDOR_KID. */
function trustSet(text) {
  const kidMatch = /^VENDOR_KID\s*=\s*"([0-9a-f]{8})?"/m.exec(text);
  const kid = kidMatch ? (kidMatch[1] ?? '') : '';
  const start = text.indexOf('VENDOR_LICENSE_PUBLIC_KEYS');
  if (start === -1) return { kid, kids: [], found: false };
  const open = text.indexOf('{', start);
  const close = text.indexOf('\n}', open);
  const body = open === -1 || close === -1 ? '' : text.slice(open + 1, close);
  // A kid is a quoted eight-hex key at the start of a dict entry.
  const kids = [...body.matchAll(/"([0-9a-f]{8})"\s*:/g)].map((m) => m[1]);
  return { kid, kids: [...new Set(kids)], found: true };
}

function judge(label, text, ours, rotation = []) {
  const { kid, kids, found } = trustSet(text);
  if (!found) {
    console.error(
      `FAIL  ${label}: no VENDOR_LICENSE_PUBLIC_KEYS in the file - this is not a licence-bearing build`,
    );
    return 1;
  }
  if (kids.length === 0) {
    console.error(
      `FAIL  ${label}: the trust set is empty, so this build can verify no licence at all. Generating the`,
    );
    console.error(
      '      vendor keypair and baking its public half is what makes a build shippable; an empty map is',
    );
    console.error(
      '      the pre-launch state, and shipping it is the failure this gate exists to stop.',
    );
    return 1;
  }
  if (!kid) {
    console.error(
      `FAIL  ${label}: the trust set carries ${kids.join(', ')} but VENDOR_KID is empty, so the production`,
    );
    console.error('      assertion has no kid to name and every start refuses.');
    return 1;
  }
  // A SET MAY CARRY MORE THAN ONE VENDOR KID (a rotation bakes the next one beside the current one), so the
  // size of the set is not the question. What may never be in it is a key whose private half we hold.
  const held = kids.filter((k) => ours.includes(k));
  if (held.length > 0) {
    console.error(
      `FAIL  ${label}: the trust set carries ${held.join(', ')}, a key we hold (it is in HELD_KIDS, and its`,
    );
    console.error(
      '      private half is in this sandbox or in devtools). A build from this tree could be licensed by us.',
    );
    return 1;
  }
  if (!kids.includes(kid)) {
    console.error(
      `FAIL  ${label}: the trust set carries ${kids.join(', ')} and VENDOR_KID names ${kid}, which is not in it.`,
    );
    return 1;
  }
  // THE ALLOWLIST. Not "is it a key we hold" but "did this business put it there": VENDOR_KID and the
  // declared rotations are the only kids a publishable build may carry. A keypair generated by a build
  // job, or any other key nobody declared, is refused here whatever it is.
  const declared = new Set([kid, ...rotation]);
  const undeclared = kids.filter((k) => !declared.has(k));
  if (undeclared.length > 0) {
    console.error(
      `FAIL  ${label}: the trust set carries ${undeclared.join(', ')}, which is neither VENDOR_KID (${kid})`,
    );
    console.error(
      `      nor a declared rotation kid (ROTATION_KIDS: ${rotation.length ? rotation.join(', ') : 'empty'}).`,
    );
    console.error(
      '      A build may verify only keys this business deliberately baked: a key invented by a build job',
    );
    console.error(
      '      would make a rehearsal artifact indistinguishable from the one a pharmacy downloads.',
    );
    return 1;
  }
  console.log(
    `PASS  ${label}: trusts the vendor kid (${kid})${kids.length > 1 ? ` and ${kids.length - 1} declared rotation kid(s)` : ''}, no key we hold, and nothing undeclared`,
  );
  return 0;
}

function plant(ours) {
  const dir = mkdtempSync(join(tmpdir(), 'packaged-trust-'));
  try {
    // The declared rotation the plants judge against. A kid that is declared is allowed; the same
    // shape with an undeclared kid is the case this tightening exists for.
    const rotation = ['a1b2c3d5'];
    const empty = join(dir, 'empty.py');
    writeFileSync(
      empty,
      'VENDOR_LICENSE_PUBLIC_KEYS: dict[str, str | None] = {\n}\nVENDOR_KID = ""\n',
    );
    const baked = join(dir, 'baked.py');
    writeFileSync(
      baked,
      'VENDOR_LICENSE_PUBLIC_KEYS: dict[str, str | None] = {\n    "a1b2c3d4": """-----BEGIN PUBLIC KEY-----\\nX\\n-----END PUBLIC KEY-----""",\n}\nVENDOR_KID = "a1b2c3d4"\n',
    );
    const unnamed = join(dir, 'unnamed.py');
    writeFileSync(
      unnamed,
      'VENDOR_LICENSE_PUBLIC_KEYS: dict[str, str | None] = {\n    "a1b2c3d4": "x",\n}\nVENDOR_KID = ""\n',
    );
    const entry = (kid) =>
      `    "${kid}": """-----BEGIN PUBLIC KEY-----\\nX\\n-----END PUBLIC KEY-----""",\n`;
    const rotationFile = join(dir, 'rotation.py');
    writeFileSync(
      rotationFile,
      `VENDOR_LICENSE_PUBLIC_KEYS: dict[str, str | None] = {\n${entry('a1b2c3d4')}${entry('a1b2c3d5')}}\nVENDOR_KID = "a1b2c3d4"\n`,
    );
    const held = join(dir, 'held.py');
    writeFileSync(
      held,
      `VENDOR_LICENSE_PUBLIC_KEYS: dict[str, str | None] = {\n${entry('a1b2c3d4')}${entry(ours[0])}}\nVENDOR_KID = "a1b2c3d4"\n`,
    );
    // THE CASE THE ALLOWLIST EXISTS FOR: the same shape as a declared rotation, with a kid nobody
    // declared - which is exactly what a keypair generated inside a build job looks like.
    const invented = join(dir, 'invented.py');
    writeFileSync(
      invented,
      `VENDOR_LICENSE_PUBLIC_KEYS: dict[str, str | None] = {\n${entry('a1b2c3d4')}${entry('a1b2c3d5')}${entry('ffee0011')}}\nVENDOR_KID = "a1b2c3d4"\n`,
    );
    const emptyRc = judge('plant(empty)', readFileSync(empty, 'utf8'), ours, rotation);
    const bakedRc = judge('plant(baked)', readFileSync(baked, 'utf8'), ours, rotation);
    const unnamedRc = judge('plant(unnamed)', readFileSync(unnamed, 'utf8'), ours, rotation);
    const rotationRc = judge('plant(rotation)', readFileSync(rotationFile, 'utf8'), ours, rotation);
    const heldRc = judge('plant(held)', readFileSync(held, 'utf8'), ours, rotation);
    const inventedRc = judge('plant(invented)', readFileSync(invented, 'utf8'), ours, rotation);
    // THE DECLARED ROTATION IS THE ONLY DIFFERENCE between the case that must pass and the case that
    // must fail: the same file, judged with an empty rotation list, is refused.
    const undeclaredRc = judge(
      'plant(rotation, nothing declared)',
      readFileSync(rotationFile, 'utf8'),
      ours,
      [],
    );
    const ok =
      emptyRc === 1 &&
      bakedRc === 0 &&
      unnamedRc === 1 &&
      rotationRc === 0 &&
      heldRc === 1 &&
      inventedRc === 1 &&
      undeclaredRc === 1;
    console.log(
      `${ok ? 'SELF-TEST PASS' : 'SELF-TEST FAIL'}  an empty map is refused (${emptyRc === 1 ? 'yes' : 'NO'}), ` +
        `a baked kid passes (${bakedRc === 0 ? 'yes' : 'NO'}), a set with no named kid is refused (${unnamedRc === 1 ? 'yes' : 'NO'}), ` +
        `a declared rotation kid passes (${rotationRc === 0 ? 'yes' : 'NO'}), a key we hold is refused (${heldRc === 1 ? 'yes' : 'NO'}), ` +
        `an invented kid is refused (${inventedRc === 1 ? 'yes' : 'NO'}), ` +
        `the same rotation file with nothing declared is refused (${undeclaredRc === 1 ? 'yes' : 'NO'})`,
    );
    return ok ? 0 : 1;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const argv = process.argv.slice(2);
const ours = heldKids();
if (ours === null) process.exit(1);
const rotation = rotationKids();
if (argv.includes('--plant')) process.exit(plant(ours));
const at = argv.indexOf('--file');
const path = at === -1 ? VENDOR : argv[at + 1];
process.exit(judge(path, readFileSync(path, 'utf8'), ours, rotation));
