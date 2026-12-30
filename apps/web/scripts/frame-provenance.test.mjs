// The rule, and the trap it exists for.
import assert from 'node:assert/strict';
import { copyFileSync, mkdtempSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { createHash } from 'node:crypto';

import {
  assertDistinctPictures,
  idatHash,
  pngSize,
  readProvenance,
  withProvenance,
} from './frame-provenance.mjs';

const fileHash = (path) => createHash('sha256').update(readFileSync(path)).digest('hex');

// THE INPUT IS IN THE REPO, NOT ON THE MACHINE THAT SHOT A PACK. These two frames were read from
// /downloads/prod-accept, so this file existed, looked like it ran, was collected by nothing (vitest's
// include is src/**/*.test.ts), and could not start anywhere else: its input lived on one box. Two
// committed 390x844 frames, about 2 KB each, keep the assertion about the STAMPING CODE, which is what a
// test in the repo can own. That a real pack is stamped is a different claim and a different command -
// node scripts/frames-stamp.mjs <pack-dir> - declared manual in check-gate-manifest.mjs.
const HERE = dirname(fileURLToPath(import.meta.url));
const A = join(HERE, '__fixtures__', 'frame-390x844-a.png');
const B = join(HERE, '__fixtures__', 'frame-390x844-b.png');
const dir = mkdtempSync(join(tmpdir(), 'frames-'));
const a = readFileSync(A);
const b = readFileSync(B);

// 1. Provenance goes in, the picture does not change.
const stamped = withProvenance(a, {
  Commit: 'deadbee',
  State: 'waiting',
  Theme: 'light',
  Viewport: '390x844',
  Font: 'system-arabic',
});
assert.equal(idatHash(stamped), idatHash(a), 'embedding provenance must not change the picture');
assert.notEqual(stamped.length, a.length, 'it must change the file, or the trap does not exist');
assert.deepEqual(readProvenance(stamped), {
  Commit: 'deadbee',
  State: 'waiting',
  Theme: 'light',
  Viewport: '390x844',
  Font: 'system-arabic',
});

// 2. Different pictures hash differently.
assert.notEqual(idatHash(a), idatHash(b));

// 3. THE TRAP: a copied frame stamped with a different State. The file differs, the picture does not.
const copied = join(dir, 'copied.png');
writeFileSync(copied, withProvenance(a, { State: 'met', Theme: 'dark', Viewport: '1440x1000' }));
assert.throws(
  () =>
    assertDistinctPictures([
      { file: A, state: 'waiting', theme: 'light', viewport: '390x844' },
      { file: copied, state: 'met', theme: 'dark', viewport: '1440x1000' },
    ]),
  /duplicate pictures in the set/,
  'a copied picture with different badges must be refused',
);

// 4. Quiet on a set of genuinely different pictures.
const distinct = join(dir, 'distinct.png');
copyFileSync(B, distinct);
assert.equal(
  assertDistinctPictures([
    { file: A, state: 'waiting', theme: 'light', viewport: '390x844' },
    { file: distinct, state: 'met', theme: 'light', viewport: '390x844' },
  ]),
  2,
);

// 5. Two frames with the SAME badge may be identical: a re-shoot is not a defect.
assert.equal(
  assertDistinctPictures(
    [
      { file: A, state: 'waiting', theme: 'light', viewport: '390x844' },
      { file: join(dir, 'again.png'), state: 'waiting', theme: 'light', viewport: '390x844' },
    ].map((f) =>
      f.file.endsWith('again.png') ? { ...f, file: (copyFileSync(A, f.file), f.file) } : f,
    ),
  ),
  1,
);

// 6. WHY THIS FILE EXISTS: a whole-file check passes the very set the IDAT check refuses.
assert.notEqual(
  fileHash(A),
  fileHash(copied),
  'the copied frame differs at file level, so a file check would pass it',
);
assert.equal(
  idatHash(readFileSync(A)),
  idatHash(readFileSync(copied)),
  'and is the same picture, which is what must be caught',
);

// 7. THE SIZE GATE: the file says what it is, and a pack that claims a width the file does not have is
// refused rather than stamped. This caught nothing tonight only because the first thing it was pointed at
// was a full-page capture whose pack height was the viewport - the reader downscaled it and the frame looked
// like a 156px-wide page. The file was 390 wide all along; the number a reader reports is not a measurement.
const size = pngSize(a);
assert.equal(size.width, 390, 'the file reports its own width');
assert.ok(size.height > 0);

// THE POPULATION, IN DIGITS: this file proves seven properties of a frame's provenance, and the set it
// proves them over is the frames it wrote into its own temp directory. "All seven assertions hold" is a
// true sentence with no number in it, which the runner's population rule refuses - and rightly, because a
// green that cannot say how many frames it examined covers an unknown set.
const frames = readdirSync(dir).filter((name) => name.endsWith('.png'));
if (frames.length === 0) {
  console.error('FAIL frame-provenance: no frame file was written, so nothing was measured');
  process.exit(1);
}
console.log(
  `frame-provenance: 7 assertions hold over ${frames.length} frame file(s) written and read back`,
);
