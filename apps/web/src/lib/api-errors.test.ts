/**
 * API-error coverage gate (UI slice, 2026-12-10).
 *
 * The API answers with a stable code from apps/api/src/pharmaos_api/errors.py
 * and an English fallback message. The screens translate the CODE, so a code
 * without dictionary text used to surface as the literal "errors.E-CAT-002" to
 * a pharmacist, and formatApiErrorMessage used to prefer the English message
 * over the code even on the Arabic screen.
 *
 * These tests pin both halves:
 *   1. every code the API can return has Arabic text (and English, the i18n
 *      gate keeps the two dictionaries aligned), read from the API's own
 *      registry so a new code fails here until it is translated;
 *   2. no error key resolves to itself in either locale;
 *   3. formatApiErrorMessage resolves code -> Arabic first, never returns the
 *      server's English on an Arabic screen, and never returns a raw key.
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { afterEach, describe, expect, it } from 'vitest';

import { ApiRequestError } from './api';
import { errorTextForCode, formatApiErrorMessage, setI18nLocale, t } from './i18n';

const ARABIC_LETTER = /[\u0621-\u064A]/;
const LATIN_LETTER = /[A-Za-z]/;

const here = path.dirname(fileURLToPath(import.meta.url));

function repoPath(...parts: string[]): string {
  const candidates = [
    path.resolve(process.cwd(), '../..', ...parts),
    path.resolve(process.cwd(), ...parts),
    path.resolve(here, '../../../..', ...parts),
  ];
  for (const candidate of candidates) {
    if (statSync(candidate, { throwIfNoEntry: false })) return candidate;
  }
  throw new Error(`cannot locate ${parts.join('/')} from ${process.cwd()}`);
}

function repoFile(...parts: string[]): string {
  return readFileSync(repoPath(...parts), 'utf8');
}

/** The API's own registry — the list of codes that can reach a screen. */
function registryCodes(): string[] {
  const source = repoFile('apps/api/src/pharmaos_api/errors.py');
  const codes = [...source.matchAll(/=\s*"(E-[A-Z]+-\d+)"/g)].map((m) => m[1] ?? '');
  expect(codes.length).toBeGreaterThan(50);
  return [...new Set(codes)];
}

/** Every code literal anywhere in the API source, not only the registry. */
function sourceCodes(): string[] {
  const root = repoPath('apps/api/src/pharmaos_api');
  const out = new Set<string>();
  const walk = (dir: string) => {
    for (const entry of readdirSync(dir)) {
      const full = path.join(dir, entry);
      if (statSync(full).isDirectory()) walk(full);
      else if (entry.endsWith('.py')) {
        for (const m of readFileSync(full, 'utf8').matchAll(/"(E-[A-Z]+-\d+)"/g)) {
          if (m[1]) out.add(m[1]);
        }
      }
    }
  };
  walk(root);
  return [...out];
}

/** The TypeScript registry the app codes against (packages/shared). */
function sharedRegistryCodes(): string[] {
  const source = repoFile('packages/shared/src/errors.ts');
  const found = [...source.matchAll(/'(E-[A-Z]+-\d+)'/g)]
    .map((m) => m[1] ?? '')
    .filter((code) => code !== '');
  return [...new Set(found)];
}

/** Error-code keys present in the dictionaries (parsed from i18n.ts). */
function dictionaryCodes(): string[] {
  const source = repoFile('apps/web/src/lib/i18n.ts');
  const found = [...source.matchAll(/'errors\.(E-[A-Z]+-\d+)'/g)]
    .map((m) => m[1] ?? '')
    .filter((code) => code !== '');
  return [...new Set(found)];
}

const registry = registryCodes();
const everyApiCode = [...new Set([...registry, ...sourceCodes()])].sort();

afterEach(() => setI18nLocale('ar'));

describe('every API error code has text a pharmacy employee can read', () => {
  it('has Arabic text for every code the API can return', () => {
    setI18nLocale('ar');
    const missing: string[] = [];
    for (const code of everyApiCode) {
      const text = errorTextForCode(code);
      if (text === null) missing.push(code);
    }
    expect(missing, `no Arabic text for: ${missing.join(', ')}`).toEqual([]);
  });

  it('Arabic error text is Arabic, not the code and not the English fallback', () => {
    setI18nLocale('ar');
    for (const code of everyApiCode) {
      const text = errorTextForCode(code);
      expect(text, code).not.toBeNull();
      expect(text, code).not.toBe(`errors.${code}`);
      expect(text, code).not.toBe(code);
      expect(ARABIC_LETTER.test(text ?? ''), `${code}: ${text}`).toBe(true);
    }
  });

  it('has English text for every code too (the dictionary stays complete)', () => {
    setI18nLocale('en');
    for (const code of everyApiCode) {
      const text = errorTextForCode(code);
      expect(text, code).not.toBeNull();
      expect(LATIN_LETTER.test(text ?? ''), `${code}: ${text}`).toBe(true);
    }
  });

  it('carries no error code the API cannot return', () => {
    const known = new Set(everyApiCode);
    const orphans = dictionaryCodes().filter((code) => !known.has(code));
    expect(orphans, `dictionary-only codes: ${orphans.join(', ')}`).toEqual([]);
  });

  it('keeps packages/shared/src/errors.ts identical to the API registry', () => {
    const shared = sharedRegistryCodes();
    const api = new Set(registry);
    const missing = registry.filter((code) => !shared.includes(code));
    const extra = shared.filter((code) => !api.has(code));
    expect(missing, `in errors.py but not in errors.ts: ${missing.join(', ')}`).toEqual([]);
    expect(extra, `in errors.ts but not in errors.py: ${extra.join(', ')}`).toEqual([]);
  });

  it('never resolves an error key to itself', () => {
    for (const locale of ['ar', 'en'] as const) {
      setI18nLocale(locale);
      for (const code of everyApiCode) {
        const key = `errors.${code}`;
        expect(t(`errors.${code}`), `${locale} ${key}`).not.toBe(key);
      }
    }
  });
});

describe('formatApiErrorMessage puts the code and the Arabic screen first', () => {
  it('shows the Arabic sentence, not the server English, for the three real failures', () => {
    setI18nLocale('ar');
    const cases: Array<[string, string]> = [
      ['E-STK-001', 'Insufficient stock.'],
      ['E-SYS-001', 'Local service unreachable.'],
      ['E-LIC-002', 'License expired — the system is in read-only mode.'],
    ];
    for (const [code, english] of cases) {
      const message = formatApiErrorMessage(new ApiRequestError(code, english));
      expect(message, code).toBe(t(`errors.${code}`));
      expect(message, code).not.toBe(english);
      expect(ARABIC_LETTER.test(message), `${code}: ${message}`).toBe(true);
    }
  });

  it('ignores the English message even when the code has no dictionary text', () => {
    setI18nLocale('ar');
    const message = formatApiErrorMessage({
      code: 'E-ZZZ-999',
      message: 'Some new English failure.',
    });
    expect(message).toBe(t('errors.E-SYS-001'));
    expect(message).not.toContain('E-ZZZ-999');
    expect(message).not.toContain('errors.');
    expect(ARABIC_LETTER.test(message)).toBe(true);
  });

  it('uses the server text only in the English UI', () => {
    setI18nLocale('en');
    expect(formatApiErrorMessage({ code: 'E-ZZZ-999', message: 'Some new English failure.' })).toBe(
      'Some new English failure.',
    );
    expect(formatApiErrorMessage({ code: 'E-ZZZ-999', message: '' })).toBe(t('errors.E-SYS-001'));
    expect(formatApiErrorMessage({ code: 'E-STK-001', message: 'Insufficient stock.' })).toBe(
      t('errors.E-STK-001'),
    );
  });

  it('never returns a raw code or a literal key for a bare error', () => {
    setI18nLocale('ar');
    const message = formatApiErrorMessage(new Error('boom'));
    expect(message).toBe(t('errors.E-SYS-001'));
    expect(message).not.toContain('errors.');
    expect(message).not.toContain('boom');
  });
});
