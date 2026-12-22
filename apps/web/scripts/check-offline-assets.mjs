/**
 * Automated Offline Assets Guard (check:offline-assets).
 *
 * PharmaOS is offline-first: UI fonts, icons, and scripts MUST be self-hosted
 * (no runtime dependencies on Google Fonts, external CDNs, or remote image
 * URLs in `apps/web/src` or `packages/ui/src`).
 *
 * Run via: `pnpm check:offline-assets` or `pnpm --filter @pharmaos/web check:offline-assets`.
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
    if (entry === 'node_modules' || entry === '.next' || entry === 'dist' || entry === '.turbo') {
      continue;
    }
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

const EXTERNAL_CDN_RE =
  /https?:\/\/(?:fonts\.googleapis\.com|fonts\.gstatic\.com|cdn\.jsdelivr\.net|unpkg\.com|cdnjs\.cloudflare\.com|esm\.sh|cdn\.tailwindcss\.com)/i;
const REMOTE_ASSET_TAG_RE = /<(?:img|script|link)\b[^>]*(?:src|href)\s*=\s*["']https?:\/\//i;
const CSS_REMOTE_URL_RE = /url\(\s*['"]?https?:\/\//i;

const sourceDirs = [path.join(repoRoot, 'apps/web/src'), path.join(repoRoot, 'packages/ui/src')];

for (const dir of sourceDirs) {
  for (const file of walk(dir, ['.ts', '.tsx', '.css'])) {
    if (isTestFile(file)) continue;
    const r = rel(file);
    const isCss = file.endsWith('.css');
    const lines = stripComments(readFileSync(file, 'utf8'), isCss).split('\n');

    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      if (EXTERNAL_CDN_RE.test(line)) {
        problems.push(
          `[External CDN] ${r}:${i + 1} references an external CDN/font host — bundle assets locally for offline-first support`,
        );
      }
      if (!isCss && REMOTE_ASSET_TAG_RE.test(line)) {
        problems.push(
          `[Remote Asset Tag] ${r}:${i + 1} loads remote img/script/link over HTTP(S) — self-host asset`,
        );
      }
      if (isCss && CSS_REMOTE_URL_RE.test(line)) {
        problems.push(
          `[Remote CSS URL] ${r}:${i + 1} uses remote url(http...) in CSS — self-host font/image`,
        );
      }
    }
  }
}

if (problems.length > 0) {
  console.error(`Offline Assets guard FAILED (${problems.length} issue(s)):`);
  for (const p of problems) console.error(`  - ${p}`);
  process.exit(1);
}

console.log('Offline Assets guard OK — no external CDNs, Google Fonts, or remote asset URLs');
