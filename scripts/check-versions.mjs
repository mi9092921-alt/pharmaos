/**
 * Automated Version Pinning Guard (check:versions).
 *
 * Enforces the CLAUDE.md Version Policy:
 *   "كل الإصدارات تُثبَّت بدقة (pinned) في lockfiles — لا نطاقات مفتوحة (^/~) للحزم الحرجة"
 *
 * Scans root `package.json`, `apps/<app>/package.json`, and `packages/<pkg>/package.json`
 * for unpinned version ranges (`^`, `~`, `*`, `latest`, `>=`, `<=`, `>`, `<`, `x`)
 * in `dependencies` and `devDependencies` (excluding `workspace:*`).
 *
 * Run via: `pnpm check:versions`.
 */
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..');

const problems = [];

const pkgFiles = [path.join(repoRoot, 'package.json')];
for (const group of ['apps', 'packages']) {
  const groupDir = path.join(repoRoot, group);
  if (!existsSync(groupDir)) continue;
  for (const entry of readdirSync(groupDir)) {
    const pkgPath = path.join(groupDir, entry, 'package.json');
    if (existsSync(pkgPath) && statSync(pkgPath).isFile()) {
      pkgFiles.push(pkgPath);
    }
  }
}

const UNPINNED_RE = /^(?:\^|~|\*|latest|[<>]=?|\d+\.x|\d+\.\*)/i;

for (const file of pkgFiles) {
  const relPath = path.relative(repoRoot, file).split(path.sep).join('/');
  const pkg = JSON.parse(readFileSync(file, 'utf8'));

  for (const section of ['dependencies', 'devDependencies']) {
    const deps = pkg[section];
    if (!deps || typeof deps !== 'object') continue;
    for (const [name, version] of Object.entries(deps)) {
      if (typeof version !== 'string') continue;
      if (version.startsWith('workspace:')) continue;
      if (UNPINNED_RE.test(version.trim())) {
        problems.push(
          `[Unpinned Version] ${relPath} (${section}) "${name}": "${version}" — pin exact version per CLAUDE.md`,
        );
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Version Pinning guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log(
  `Version Pinning guard OK — all dependencies pinned across ${pkgFiles.length} package.json files`,
);
