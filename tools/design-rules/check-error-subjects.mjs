#!/usr/bin/env node
/**
 * A FAILURE MESSAGE NAMES WHAT FAILED.
 *
 * THE INSTANCE, 2026-12-20. Settings rendered «تعذر إتمام العملية. أعد المحاولة، وإن تكرر الخطأ أبلغ
 * المالك أو المدير بما كنت تفعله وقت ظهوره» on a page whose only operation is loading that branch's
 * settings. The person reading it cannot tell whether the page failed to load, a save failed, or the
 * session expired - and those three need three different next actions. The same night, the admin screen
 * shipped «هذا الصف» - "this row" - for a row nobody could see, and was fixed to name the row and its
 * number. One is a sentence with no subject; the other is a subject with no referent. This gate is about
 * the first.
 *
 * WHAT IT WALKS. The dictionary, because the dictionary is where every screen's words live:
 *
 *   A. `errors.*` - the dictionary's own contract says these are error messages ("API errors arrive as
 *      stable codes and are translated here"). Every one is a failure message by construction, whether or
 *      not this scan finds its call site.
 *   C. any key rendered at an error site in `apps/web/src`: a `t('key')` inside `toast.error(...)`, an
 *      `errorText=` / `errorMessage=` prop, a `QueryError`/`QueryState` error slot, `setError(...)`,
 *      `onError=`, or a `catch` block. Each carries its file:line, because a claim about where a string is
 *      rendered is worth nothing without the place.
 *
 * A key whose NAME says "failed" but which no screen renders as a failure is NOT in the population: the
 * audit log's column headers («الخطأ», «المحاولات الفاشلة») and its retry button («حاول تاني») are labels,
 * not messages, and a gate that flagged them would be right about its pattern and wrong about the product.
 * They are counted and printed separately as NOT JUDGED so the exclusion is visible instead of silent.
 *
 * WHAT "NAMES ITS SUBJECT" MEANS, exactly, because a rule that cannot be checked is a slogan:
 *
 *   1. it interpolates the thing that failed - `{name}`, `{branch}`, `{count}`. A field is a subject.
 *   2. it contains a subject term from SUBJECTS below - a noun naming something in this product a person
 *      can point at: a branch, a user, a drug, a shift, the server, the connection, a session.
 *   3. it is declared exempt, with a reason, in error-subjects.exempt.json.
 *
 * THE LEXICON IS TYPED BY A PERSON, AND THAT IS THE WEAK POINT. It is printed on every run so a reader can
 * see what the rule looked for, and the failure line names what to do: name the subject, interpolate a
 * field, or write the exemption. A generic word is deliberately absent from it: «العملية» ("the operation")
 * is the archetype of the sentence this gate exists to catch, so it cannot also be the word that excuses it.
 *
 * WHAT THIS GATE CANNOT SEE. It reads strings, so it cannot see whether the subject named is the RIGHT
 * one: «تعذر حفظ إعدادات الفرع» on a load failure names a subject and is still wrong. It also judges the
 * Arabic dictionary only. The English dictionary is not judged, because the lexicon is Arabic and an
 * English arm needs its own; pretending the Arabic list judges English would be a population narrower than
 * its name. English keys are counted and printed as NOT JUDGED, with the reason.
 *
 * Usage: node tools/design-rules/check-error-subjects.mjs [--list] [--json] [--plant] [--exempt <path>]
 */

import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { readdirSync, statSync } from 'node:fs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const argv = process.argv.slice(2);
const flag = (name) => argv.includes(name);
const opt = (name, fallback) => {
  const at = argv.indexOf(name);
  return at === -1 ? fallback : argv[at + 1];
};

const I18N = opt('--i18n', join(ROOT, 'apps/web/src/lib/i18n.ts'));
const SRC = opt('--src', join(ROOT, 'apps/web/src'));
const EXEMPT = opt('--exempt', join(ROOT, 'tools/design-rules/error-subjects.exempt.json'));
const LIST = flag('--list');
const JSON_OUT = flag('--json');
const PLANT = flag('--plant');

// A NOUN A PERSON CAN POINT AT. Stems, not full words, so the article and the preposition ride along:
// «بالخادم» contains «خادم», «للفرع» contains «فرع». Every entry is something the product has a screen for,
// a record of, or a connection to - not a synonym for "it did not work".
// THE FIRST VERSION OF THIS LIST WAS TOO SHORT AND THE GATE'S FIRST RUN PROVED IT: 56 findings, most of them
// messages that DO name their subject in a word the list had never heard of - «الهاتف», «البوابة»,
// «الاستيراد», «السلة», «الورق». A gate that flags a correct sentence teaches its reader to skip it, which is
// worse than no gate. The list below is what the product's own screens call the things that can fail; it is
// still typed by a person, which is why it prints on every --list run.
const SUBJECTS = [
  'هوية',
  'موافقة',
  'مصروف',
  'فرع',
  'فروع',
  'مستخدم',
  'حساب',
  'صلاحي',
  'دور',
  'كلمة',
  'باركود',
  'رمز',
  'مصادق',
  'تحقق',
  'صنف',
  'أصناف',
  'دواء',
  'أدوية',
  'مخزون',
  'مخزن',
  'كمية',
  'سعر',
  'أسعار',
  'دفعة',
  'صلاحية',
  'فاتورة',
  'فواتير',
  'إيصال',
  'مرتجع',
  'مشتريات',
  'بيع',
  'شراء',
  'طلب',
  'وردية',
  'كاشير',
  'درج',
  'عميل',
  'عملاء',
  'مورد',
  'تقرير',
  'تقارير',
  'سجل',
  'تدقيق',
  'سلة',
  'إقرار',
  'خصم',
  'استبدال',
  'خادم',
  'اتصال',
  'شبكة',
  'إنترنت',
  'جلسة',
  'تسجيل',
  'دخول',
  'جهاز',
  'هاتف',
  'تطبيق',
  'طابعة',
  'ملف',
  'ملفات',
  'بيانات',
  'نسخة',
  'نسخ',
  'ترخيص',
  'اشتراك',
  'برنامج',
  'إعداد',
  'تاريخ',
  'وقت',
  'وحدة',
  'تحويل',
  'استلام',
  'استيراد',
  'تجهيز',
  'صرف',
  'وصفة',
  'تفاعل',
  'تداخل',
  'تنبيه',
  'إشعار',
  'صيدلي',
  'مالك',
  'مدير',
  'إجازة',
  'عنوان',
  'نص',
  'حروف',
  'صيان',
  'سطر',
  'تسلسل',
  'عبوة',
  'ورق',
  'تعليق',
  'بوابة',
  'ساعة',
  'نسبة',
  'قيمة',
  'مبلغ',
  'رصيد',
  'تحصيل',
  'تسوية',
  // A FINANCIAL PERIOD IS A THING THE READER POINTS AT, and the finance screen closes and reopens one by
  // name. It was missing from this lexicon, so «لم يُقفل الشهر» - which does name its subject - was
  // reported as naming none. Measured 30 Dec 2026: the two finance keys were the only failures left in
  // 198 judged messages, and the gate was telling the truth about the lexicon rather than about the copy.
  'شهر',
  'فترة',
  'طباعة',
  'أرقام',
  'افتتاح',
  'سماح',
  'صف',
  'صفوف',
  'استعاد',
  'مطابق',
  'شركة',
  'مصنع',
  'آجل',
  'نواقص',
  'حالة',
  'مصادر',
  'تغليف',
  'تعبئة',
];
const PLACEHOLDER = /\{[^}]+\}/;
// A key whose NAME says failure. Used only to compute the NOT JUDGED list.
const FAIL_NAME =
  /(^|[._-])(error|errors|failed|failure|unable|unavailable|offline|denied|invalid|retry)([._-]|$)/i;

// ── the dictionary ───────────────────────────────────────────────────────────────────────────────────
const source = readFileSync(I18N, 'utf8');
const PAIR = /'([^']+)':\s*(?:\n\s*)?'((?:[^'\\]|\\.)*)'/g;

function localeBlock(locale, text) {
  const start = text.indexOf(`  ${locale}: {`);
  if (start === -1) throw new Error(`i18n: no "${locale}" dictionary in ${I18N}`);
  const next = text.indexOf('\n  en: {', start);
  return locale === 'ar' && next !== -1 ? text.slice(start, next) : text.slice(start);
}
function pairsOf(block) {
  const out = new Map();
  for (const m of block.matchAll(PAIR)) out.set(m[1], m[2]);
  return out;
}

// ── where a string is rendered as a failure ──────────────────────────────────────────────────────────
// The markers are the shapes this codebase uses to put a sentence in front of a person as a failure. Each
// one is a place the reader has already decided the news is bad, so the sentence has to say what happened.
// `<QueryState` is deliberately NOT a marker: it renders the loading, empty and error slots of a query, so
// a key passed to it may be an empty state («لا نتائج») rather than a failure message. Its error slot is
// `errorText=`, which is a marker on its own.
const SITES = [
  'toast.error(',
  'toast.error (',
  'errorText=',
  'errorText:',
  'errorMessage=',
  'errorMessage:',
  '<QueryError',
  'setError(',
  'onError=',
  'catch',
  'throw new',
  'formatApiErrorMessage(',
  'variant="error"',
];
const CALL = /\bt\(\s*'([^']+)'/g;

function walk(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    const st = statSync(full);
    if (st.isDirectory()) out.push(...walk(full));
    else if (/\.(tsx?|mjs)$/.test(name) && !/\.test\.(tsx?)$/.test(name)) out.push(full);
  }
  return out;
}

// A WALK THAT READ NOTHING HAS NOT JUDGED ANYTHING. check:gate-subjects asks every gate that walks a
// directory this question, and this one could not answer it: with src/ missing it would have printed
// "0 failure message(s) judged" and exited 0, a green about a population of nothing. Measured 30 Dec 2026.
const SOURCE_FILES = walk(SRC);
// A WALK THAT READ NOTHING HAS NOT JUDGED ANYTHING: without this, a checkout missing src/ prints
// "0 failure message(s) judged" and exits 0, a green about a population of nothing.
if (SOURCE_FILES.length === 0) {
  console.error(`FAIL: no .ts/.tsx source under ${SRC} - this check measured nothing`);
  process.exit(2);
}

function errorSites(files) {
  const hits = new Map();
  let scanned = 0;
  let calls = 0;
  for (const file of files) {
    const text = readFileSync(file, 'utf8');
    scanned += 1;
    for (const m of text.matchAll(CALL)) {
      calls += 1;
      // THE STRING MUST BE THE ARGUMENT OF THE FAILURE SITE, NOT A SIBLING IN ITS BLOCK. A 220-character
      // window swept up retry buttons and column headers that happened to sit near a `catch`: «إعادة
      // المحاولة» is a button label, and a gate that calls it a failure message with no subject is wrong
      // about the product. So the nearest marker has to end close to the call, and nothing that closes a
      // statement or a JSX expression may sit in between - `}>{t('...')}` is a child element, not an
      // argument.
      const before = text.slice(Math.max(0, m.index - 60), m.index);
      let marker = null;
      let gap = null;
      for (const s of SITES) {
        const at = before.lastIndexOf(s);
        if (at === -1) continue;
        const between = before.slice(at + s.length);
        if (/[};>]/.test(between)) continue;
        if (gap === null || between.length < gap) {
          gap = between.length;
          marker = s;
        }
      }
      // A LABEL IS NOT A MESSAGE, EVEN IN AN ERROR PATH. `retryLabel={t('common.retry')}` is the retry
      // control's text inside a QueryState that also takes `errorText`; the marker found above is
      // errorText=, and what sits between it and the call is a prop whose name ends in `label`. Counting
      // it made a button's word ("Retry") a failure message that names no subject. This is the same
      // distinction the doc draws for a bare t() in JSX: a control's text is not a sentence about a failure.
      if (/[Ll]abel\s*=\s*\{?\s*$/.test(before)) continue;
      if (!marker) continue;
      const line = text.slice(0, m.index).split('\n').length;
      const rel = file.slice(ROOT.length + 1);
      if (!hits.has(m[1])) hits.set(m[1], []);
      hits.get(m[1]).push({ where: `${rel}:${line}`, marker });
    }
  }
  return { hits, scanned, calls };
}

// ── the judgement ───────────────────────────────────────────────────────────────────────────────────
// THE FAILURE STATEMENT IS THE FIRST SENTENCE. The rest of a message is the next step - «أعد المحاولة»،
// «أبلغ المالك أو المدير» - and a subject term found there is not the message naming what failed. The default
// error sentence passed this gate on its first run for exactly that reason: it says "tell the owner or the
// manager", and «المالك» was in the lexicon. Split on the sentence end only; a comma or a colon stays inside,
// because «اعتماد مرفوض: أسطر بحاجة لإعادة عدّ» names its subject after the colon.
// ...AND AN INSTRUCTION IS NOT A STATEMENT OF FAILURE. «أعد المحاولة»، «أبلغ المالك»، «راجع الكميات» tell the
// reader what to do next; a noun inside them is not the message naming what failed. Sentences that open with
// an imperative are dropped before the subject test, so the gate reads the sentences that report, not the
// ones that instruct. This is the second correction the first run forced: the default error sentence passed
// because it says "tell the owner or the manager", and «راجع الكميات. توجد كمية غير صالحة» failed even though
// its second sentence names the quantity.
const IMPERATIVE =
  /^(أعد|حاول|راجع|اختر|افتح|حدّث|حدث|أبلغ|تحقق|انتظر|أكمل|جدّد|جدد|اكتب|اضغط|أضف|احذف|أصلح|تواصل|جرّب|اضبط|أدخل|حدد|أدخل|صحّح|أغلق|أغلق|سجّل|سجل|اتصل|اقرأ|اختر|استخدم)(?=\s|$)/;
const DECLARATIVE = (value) =>
  value
    .split(/(?<=[.!؟])\s+/)
    .map((sentence) => sentence.replace(/[.!؟]+$/, '').trim())
    .filter((sentence) => sentence.length > 0 && !IMPERATIVE.test(sentence));
function statement(value) {
  const declaratives = DECLARATIVE(value);
  return declaratives.length ? declaratives.join('. ') : value;
}
// A POINTER IS NOT A SUBJECT, AND IT IS ITS OWN KIND. «هذا الصف محسوم بالفعل» names a row the reader cannot
// see and cannot count to - the admin screen shipped exactly that sentence and the fix was to name the row and
// its number. But a pointer is a weaker signal than silence: «لا يمكن تسجيل هذا الفرع لأن منظومة الإيصال
// الإلكتروني ليست منظومة البلد» does name the thing, twice, and only a sentence whose EVERY subject term sits
// behind هذا/هذه/ذلك/تلك is a pointer. Those are printed as their own list with their own count and they do
// not fail this gate: the parent asked for one class, and a second class that also fails would blur it.
function pointerOnly(head) {
  let seen = 0;
  for (const term of SUBJECTS) {
    let at = head.indexOf(term);
    while (at !== -1) {
      seen += 1;
      // «هذا الصف» and «هذه الفاتورة» carry the definite article between the pointer and the noun, so the
      // article has to be allowed for. Without it the plant for this arm read «هذا ال» and called a pointer a
      // plain subject.
      const back = head.slice(Math.max(0, at - 10), at);
      if (!/(?:هذا|هذه|ذلك|تلك)\s+(?:ال)?$/.test(back)) return false;
      at = head.indexOf(term, at + 1);
    }
  }
  return seen > 0;
}
function subjectTerm(value) {
  const head = statement(value);
  return SUBJECTS.find((t) => head.includes(t)) ?? null;
}
function judge(key, value, exempt) {
  const field = statement(value).match(PLACEHOLDER);
  if (field) return { verdict: 'names-a-field', detail: field[0] };
  const term = subjectTerm(value);
  if (term && pointerOnly(statement(value)))
    return { verdict: 'points-at-a-subject', detail: term };
  if (term) return { verdict: 'names-a-subject', detail: term };
  if (exempt) return { verdict: 'exempt', detail: exempt };
  return { verdict: 'no-subject', detail: null };
}

function readExempt(path) {
  try {
    const raw = JSON.parse(readFileSync(path, 'utf8'));
    if (!raw || typeof raw !== 'object') return {};
    // Keys starting with `_` are the file's own note, not exemptions: a note is not an excuse for a string.
    return Object.fromEntries(Object.entries(raw).filter(([k]) => !k.startsWith('_')));
  } catch {
    return {};
  }
}

function run(i18nText, siteHits) {
  const ar = pairsOf(localeBlock('ar', i18nText));
  const en = pairsOf(localeBlock('en', i18nText));
  const exempt = readExempt(EXEMPT);

  const population = new Map(); // key -> arm
  for (const key of ar.keys()) if (key.startsWith('errors.')) population.set(key, 'A:errors.*');
  for (const key of siteHits.keys())
    if (ar.has(key) && !population.has(key)) population.set(key, 'C:error-site');

  const namedLikeFailure = [...ar.keys()].filter((k) => FAIL_NAME.test(k) && !population.has(k));

  const findings = [];
  const pointers = [];
  const accepted = { field: 0, subject: 0, exempt: 0 };
  for (const [key, arm] of population) {
    const value = ar.get(key);
    const verdict = judge(key, value, exempt[key]);
    if (verdict.verdict === 'points-at-a-subject') {
      pointers.push({
        key,
        arm,
        detail: verdict.detail,
        value,
        where: (siteHits.get(key) ?? []).map((s) => s.where),
      });
    } else if (verdict.verdict === 'no-subject') {
      findings.push({
        key,
        arm,
        kind: verdict.verdict,
        detail: verdict.detail,
        value,
        where: (siteHits.get(key) ?? []).map((s) => s.where),
        en: en.get(key) ?? null,
      });
    } else if (verdict.verdict === 'names-a-field') accepted.field += 1;
    else if (verdict.verdict === 'names-a-subject') accepted.subject += 1;
    else accepted.exempt += 1;
  }

  // A STALE EXEMPTION IS A HOLE WITH A REASON ATTACHED. An entry whose key no longer fails, or whose key is
  // no longer in the population at all, is a sentence somebody once had to excuse and nobody re-read.
  // AN EXEMPTION IS STALE WHEN THE KEY NO LONGER NEEDS IT. Asking "is it still a finding" was wrong by
  // construction: an exempted key is never in the findings, so every live exemption would have read as stale.
  //
  // A SITE EXEMPTION IS STALE WHEN THE SITE STOPS RENDERING THE KEY. The composite key `key@file:line` is never
  // a member of `population`, which holds bare keys, so the bare-key test read every site exemption as stale
  // the moment it was written: naming a site removed it from the population the exemption was checked against,
  // and the only way to use the mechanism was to delete the entry, which is the same as not having one.
  const stale = Object.keys(exempt).filter((k) => {
    const at = k.lastIndexOf('@');
    if (at > 0) {
      const key = k.slice(0, at);
      const where = k.slice(at + 1);
      if (!population.has(key)) return true;
      return !(siteHits.get(key) ?? []).some((s) => s.where === where);
    }
    return !population.has(k) || judge(k, ar.get(k), null).verdict !== 'no-subject';
  });

  // EVERY RENDER SITE OF AN EXEMPT KEY IS ITS OWN DECISION. Exempting the default sentence is right - it is the
  // fallback for a code nobody mapped - but an exemption that covers the ten places a screen CHOSE to print it
  // is a loophole: the screen that knows its subject and the one that does not become indistinguishable. So a
  // site that still renders an exempt key must be named in the exemption file as `key@file:line` with its own
  // reason, and the gate is green only when there are none left.
  const siteExemptions = Object.fromEntries(
    Object.entries(exempt).filter(([k]) => k.includes('@')),
  );
  const undecided = [];
  for (const key of Object.keys(exempt).filter((k) => !k.includes('@'))) {
    for (const site of siteHits.get(key) ?? []) {
      if (siteExemptions[`${key}@${site.where}`]) continue;
      undecided.push({ key, where: site.where });
    }
  }
  const noReason = Object.entries(exempt)
    .filter(([, reason]) => typeof reason !== 'string' || reason.trim().length < 12)
    .map(([k]) => k);

  return {
    ar,
    en,
    population,
    findings,
    pointers,
    accepted,
    namedLikeFailure,
    stale,
    noReason,
    exempt,
    undecided,
    siteExemptions,
  };
}

const { hits, scanned, calls } = errorSites(SOURCE_FILES);
if (scanned === 0) {
  console.error(`FAIL: no .tsx/.ts source under ${SRC} - this check measured nothing`);
  process.exit(2);
}
const result = run(source, hits);
const {
  population,
  findings,
  pointers,
  accepted,
  namedLikeFailure,
  stale,
  noReason,
  exempt,
  undecided,
} = result;

// ── plants: the check's first run is a test of the check ────────────────────────────────────────────
if (PLANT) {
  const dir = mkdtempSync(join(tmpdir(), 'errsubj-'));
  const body = (pairs) =>
    `export const dictionaries = {\n  ar: {\n${pairs.map(([k, v]) => `    '${k}': '${v}',`).join('\n')}\n  },\n  en: {\n    'plant.generic': 'The operation could not be completed',\n  },\n};\n`;
  const cases = [
    {
      name: 'generic',
      pairs: [['errors.E-PLT-001', 'تعذر إتمام العملية. أعد المحاولة']],
      want: 'no-subject',
    },
    {
      name: 'subject',
      pairs: [['errors.E-PLT-002', 'تعذر تحميل إعدادات الفرع. أعد المحاولة']],
      want: 'names-a-subject',
    },
    {
      name: 'field',
      pairs: [['errors.E-PLT-003', 'تعذر تحميل {name}. أعد المحاولة']],
      want: 'names-a-field',
    },
    {
      name: 'server',
      pairs: [['errors.E-PLT-004', 'تعذر الاتصال بالخادم. تحقق من الشبكة']],
      want: 'names-a-subject',
    },
    {
      name: 'pointer',
      pairs: [['errors.E-PLT-005', 'هذا الصف محسوم بالفعل. افتح الصنف نفسه']],
      want: 'points-at-a-subject',
    },
    {
      name: 'instruction',
      pairs: [['errors.E-PLT-006', 'تعذر إتمام العملية. أبلغ المالك أو المدير']],
      want: 'no-subject',
    },
    {
      name: 'second-sentence',
      pairs: [['errors.E-PLT-007', 'راجع الكميات. توجد كمية غير صالحة']],
      want: 'names-a-subject',
    },
  ];
  let ok = true;
  console.log(`  self-test: ${cases.length} case(s) over the lexicon's own verdicts`);
  for (const c of cases) {
    const file = join(dir, `${c.name}.ts`);
    writeFileSync(file, body(c.pairs));
    const text = readFileSync(file, 'utf8');
    const ar = pairsOf(localeBlock('ar', text));
    const verdict = judge(c.pairs[0][0], ar.get(c.pairs[0][0]), null).verdict;
    const pass = verdict === c.want;
    if (!pass) ok = false;
    console.log(
      `  plant ${c.name}: wanted ${c.want}, got ${verdict} - ${pass ? 'caught' : 'MISSED'}`,
    );
  }
  // the exemption arm, on the real path
  const exemptVerdict = judge(
    'errors.E-PLT-001',
    'تعذر إتمام العملية',
    'the default for an unknown cause',
  );
  const exemptPass = exemptVerdict.verdict === 'exempt';
  if (!exemptPass) ok = false;
  console.log(
    `  plant exempt: wanted exempt, got ${exemptVerdict.verdict} - ${exemptPass ? 'caught' : 'MISSED'}`,
  );
  rmSync(dir, { recursive: true, force: true });
  console.log(
    ok
      ? '\nPLANT CAUGHT: every plant landed on its verdict'
      : '\nPLANT NOT CAUGHT: the check does not decide what it says it decides',
  );
  process.exit(ok ? 0 : 2);
}

// ── report ─────────────────────────────────────────────────────────────────────────────────────────
if (JSON_OUT) {
  console.log(
    JSON.stringify(
      {
        population: population.size,
        scanned_files: scanned,
        t_calls: calls,
        findings: findings.map((f) => ({ key: f.key, arm: f.arm, value: f.value, where: f.where })),
        accepted,
        named_like_failure_not_judged: namedLikeFailure.length,
        stale_exemptions: stale,
        exemptions_without_reason: noReason,
      },
      null,
      2,
    ),
  );
  process.exit(findings.length ? 1 : 0);
}

const A = [...population.values()].filter((v) => v.startsWith('A:')).length;
const C = population.size - A;
console.log(
  `error subjects: ${population.size} failure message(s) judged - ${A} from errors.* (the dictionary's own ` +
    `contract) and ${C} more found at an error site in ${scanned} source file(s) across ${calls} t() call(s); ` +
    `lexicon: ${SUBJECTS.length} subject term(s), ${SITES.length} render marker(s)`,
);
console.log(
  `  accepted: ${accepted.subject} name a subject, ${accepted.field} interpolate the thing that failed, ` +
    `${accepted.exempt} declared exempt`,
);
// A GREEN WITH NO COUNTS IS A CLAIM. Every exemption is printed beside the failure count, so a reader sees
// "0 failure(s), 3 exemption(s)" rather than a bare OK and has to trust that nothing was excused silently.
{
  const keys = Object.keys(exempt).filter((k) => !k.startsWith('_'));
  const siteEntries = keys.filter((k) => k.includes('@'));
  console.log(
    `  ${findings.length} failure(s), ${keys.length} exemption(s) beside them: ` +
      `${keys.length - siteEntries.length} for a whole key, ${siteEntries.length} for a named render site`,
  );
  for (const k of siteEntries) console.log(`    exempt site: ${k}`);
}
console.log(
  `  NOT JUDGED: ${namedLikeFailure.length} key(s) whose NAME says failure but which no screen renders as one ` +
    '(column headers and retry buttons are labels, not messages); the English dictionary is not judged either, ' +
    'because the lexicon is Arabic',
);

if (findings.length) {
  console.error(
    `\nFAIL: ${findings.length} failure message(s) name no subject. Each one leaves the reader ` +
      'unable to tell a load failure from a save failure from an expired session, and those need three ' +
      'different next actions:',
  );
  for (const f of findings) {
    const where = f.where.length ? ` at ${f.where.slice(0, 3).join(', ')}` : '';
    console.error(`  ${f.key} [${f.arm}]${where}`);
    console.error(`    «${f.value}»`);
  }
  console.error(
    '\n  Fix by naming the thing that failed («تعذر تحميل إعدادات الفرع»), by interpolating it (' +
      '«تعذر تحميل {name}»), or by declaring the exemption with a reason in ' +
      `${EXEMPT.slice(ROOT.length + 1)}.`,
  );
}

if (pointers.length) {
  console.log(
    `\n${pointers.length} message(s) whose only subject is a pointer - «هذا الصف» for a row the reader cannot ` +
      'identify. Not counted as a failure here, because a pointer at least points at something, but it is the ' +
      'class the admin screen fixed by naming the row and its number:',
  );
  for (const f of pointers) console.log(`  ${f.key} [${f.arm}] «${f.value.slice(0, 70)}»`);
}

if (undecided.length) {
  console.error(
    `\nFAIL: ${undecided.length} render site(s) of an exempt key are undecided. The exemption covers the ` +
      'fallback for a code nobody mapped; it does not cover a screen that CHOSE to print the generic sentence ' +
      'where it knew its subject. Give the screen its own sentence, or name the site here as ' +
      '`key@file:line` with a reason of its own:',
  );
  for (const u of undecided) console.error(`  ${u.key}@${u.where}`);
}

if (stale.length) {
  console.error(
    `\nFAIL: ${stale.length} stale exemption(s) - the key no longer fails, or is no longer in the population:`,
  );
  for (const k of stale) console.error(`  ${k}: ${exempt[k]}`);
}
if (noReason.length) {
  console.error(`\nFAIL: ${noReason.length} exemption(s) with no reason written:`);
  for (const k of noReason) console.error(`  ${k}`);
}

if (LIST) {
  console.log('\n  the lexicon, which is what "names a subject" means here:');
  console.log(`    ${SUBJECTS.join(' · ')}`);
  if (namedLikeFailure.length) {
    console.log('\n  named like a failure, not judged (a label is not a message):');
    for (const k of namedLikeFailure.slice(0, 60)) console.log(`    ${k}`);
    if (namedLikeFailure.length > 60)
      console.log(`    ... and ${namedLikeFailure.length - 60} more`);
  }
}

if (!population.size) {
  console.error(
    '\nFAIL: the population is empty. A gate that judged nothing and a gate that judged everything and found ' +
      'nothing print identically, so this is a failure and not a pass.',
  );
  process.exit(2);
}

const failed =
  findings.length > 0 || undecided.length > 0 || stale.length > 0 || noReason.length > 0;
if (!failed)
  console.log(
    `\nerror-subjects gate OK: ${population.size} failure message(s), every one names what failed`,
  );
process.exit(failed ? 1 : 0);
